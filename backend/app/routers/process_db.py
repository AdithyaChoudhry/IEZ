"""
Process Data Management API (/process-db): requisitions from the Standard Process DB template, IODB synchronisation and
consolidation of completed files into the project's Master Process DB.

Every project route needs a signed-in user and an existing project (iEZ has no per-project membership). The endpoints are plain
functions, so they run in the thread pool and never block the server.
"""
import io
import json
import re
import sys
from typing import List, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from ..auth.models import User
from ..deps import get_current_user, get_db
from ..models.document_registry import Project

sys.path.insert(0, '/app')
from ..services import process_db as S  # noqa: E402
from utils.process_db import workbook as W  # noqa: E402
from utils.process_db.instruments import IodbError, analyze_iodb, type_listing  # noqa: E402
from utils.process_db.template import TemplateError, load_template  # noqa: E402

router = APIRouter(prefix="/process-db", tags=["Process Data Management"])

_PROJECT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,39}$")
_XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
_MAX_IODB = 40 * 1024 * 1024
_MAX_FILES = 40


def _template():
    try:
        return load_template()
    except TemplateError as exc:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(exc))


def _project(db: Session, project_id: str) -> str:
    pid = (project_id or "").strip()
    if not _PROJECT.match(pid) or db.query(Project).filter_by(project_id=pid).first() is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Select an existing project.")
    return pid


def _iodb(file: UploadFile) -> bytes:
    if not (file.filename or "").lower().endswith((".xlsx", ".xlsm", ".xls")):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Upload the IODB as an Excel file.")
    data = file.file.read(_MAX_IODB + 1)
    if not data or len(data) > _MAX_IODB:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="The IODB file is empty or larger than 40 MB.")
    return data


def _analysis(data: bytes, t):
    try:
        return analyze_iodb(data, t)
    except IodbError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))


def _run(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except S.ProcessDbError as exc:
        raise HTTPException(status_code=exc.code, detail=str(exc))


def _download(data: bytes, filename: str, extra: Optional[dict] = None) -> StreamingResponse:
    headers = {"Content-Disposition": f'attachment; filename="{filename}"', "Content-Length": str(len(data)),
               "Access-Control-Expose-Headers": "Content-Disposition, X-Process-Db", "Cache-Control": "no-store"}
    if extra:
        headers["X-Process-Db"] = json.dumps(extra)
    return StreamingResponse(io.BytesIO(data), media_type=_XLSX, headers=headers)


@router.get("/template")
def template_info(user: User = Depends(get_current_user)):
    return _template().public()


@router.post("/analyze")
def analyze(iodb_file: UploadFile = File(...), user: User = Depends(get_current_user)):
    """The eligible physical instruments of an IODB, by instrument profile."""
    t = _template()
    a = _analysis(_iodb(iodb_file), t)
    return {"sha256": a.sha256, "summary": a.summary, "columns": a.columns, "notes": a.notes, "review": a.review[:500],
            "review_total": len(a.review), "template": {"name": t.name, "version": t.version}, **type_listing(a, t)}


@router.post("/requisition")
def requisition(iodb_file: UploadFile = File(...), selection: str = Form(...), project_id: str = Form(""),
                user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """
    selection = {"all": bool, "profiles": [key], "tags": [tag] | null, "additional": [heading],
                 "include_existing": bool, "acknowledge_provisional": bool}
    -> the requisition workbook (one sheet, PROCESS_DB). Nothing stored is changed.
    """
    t = _template()
    try:
        sel = json.loads(selection)
        everything = bool(sel.get("all"))
        keys = [str(k) for k in sel.get("profiles") or []]
        tags = sel.get("tags")
        extra = [str(h) for h in sel.get("additional") or []]
    except (ValueError, AttributeError, TypeError):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="The selection is not valid.")
    a = _analysis(_iodb(iodb_file), t)
    unknown = [k for k in keys if k not in t.profiles]
    if unknown:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Unknown instrument profile: {', '.join(unknown)}.")
    bad = [h for h in extra if t.heading(h) is None]
    if bad:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Not a master Process DB column: {', '.join(bad)}.")
    if everything:
        chosen = a.instruments
        columns = t.headings
    else:
        if not keys:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Select an instrument type.")
        chosen = [x for x in a.instruments if x.profile in keys]
        if tags is not None:
            wanted = {str(v).strip().casefold() for v in tags}
            outside = wanted - {x.tag.casefold() for x in chosen}
            if outside:
                raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=
                                    f"Not an eligible instrument of the selected type(s) in this IODB: {', '.join(sorted(outside)[:8])}.")
            chosen = [x for x in chosen if x.tag.casefold() in wanted]
        columns = t.ordered([*t.standard, *(h for k in keys for h in t.profiles[k].fields), *(t.heading(h) for h in extra)])
    if not chosen:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="No eligible instrument is selected: nothing to generate.")
    used = sorted({x.profile for x in chosen if x.profile})
    provisional = [t.profiles[k].label for k in used if t.profiles[k].provisional]
    if provisional and not sel.get("acknowledge_provisional"):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=
                            "These mappings are provisional and need engineering review; acknowledge it to generate: " + ", ".join(provisional) + ".")
    existing: dict = {}
    filled = 0
    if sel.get("include_existing"):
        pid = _project(db, project_id)
        existing = S.snapshot(db, _run(S.require_master, db, pid))
    rows, shaded = [], set()
    extras = {t.heading(h) for h in extra}
    for n, x in enumerate(chosen, 1):
        row = {t.standard[0]: n, **x.standard}
        held = existing.get(x.tag_key, {}).get("values", {})
        for h in columns[len(t.standard):]:
            if h in held:
                row[h] = held[h]
                filled += 1
        if everything or len(keys) > 1:                      # shade what does not apply to this instrument's profile
            mapped = set(t.profiles[x.profile].fields) | extras if x.profile else set()
            if x.profile:
                shaded |= {(n - 1, h) for h in columns[len(t.standard):] if h not in mapped}
        rows.append(row)
    pid = project_id.strip() if _PROJECT.match(project_id.strip() or "-") else ""
    data = W.build(t, columns, rows, shaded, meta={"kind": "requisition", "template": t.version, "project": pid,
                                                   "profiles": used if not everything else ["all"], "extra": sorted(extras)})
    if everything:
        name = "Process_DB_All_Instruments"
    elif len(used) == 1:
        p = t.profiles[used[0]]
        name = "Process_DB_" + W.slug(f"{p.measuring} {p.name}")
    else:
        name = f"Process_DB_Selected_{len(used)}_Instrument_Types"
    return _download(data, name + ".xlsx", {"instruments": len(rows), "columns": len(columns), "existing_values": filled,
                                            "provisional": len(provisional)})


# ── the project's Master Process DB ───────────────────────────────────────────────────────────────────────────
@router.get("/projects/{project_id}/status")
def project_status(project_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return S.status(db, _project(db, project_id), _template())


@router.post("/projects/{project_id}/sync/preview")
def sync_preview(project_id: str, iodb_file: UploadFile = File(...), user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    pid, t = _project(db, project_id), _template()
    return S.sync_preview(db, pid, _analysis(_iodb(iodb_file), t), t, iodb_file.filename or "IODB.xlsx")


@router.post("/projects/{project_id}/sync")
def sync_apply(project_id: str, iodb_file: UploadFile = File(...), base_version: int = Form(...), iodb_sha256: str = Form(...),
               user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    pid, t = _project(db, project_id), _template()
    a = _analysis(_iodb(iodb_file), t)
    if a.sha256 != iodb_sha256:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="This is not the IODB that was reviewed. Review the changes again.")
    return _run(S.sync_apply, db, pid, a, t, iodb_file.filename or "IODB.xlsx", base_version, user.username)


@router.get("/projects/{project_id}/master")
def master_view(project_id: str, search: str = "", name: str = "", measuring: str = "", profile: str = "", coverage: str = "",
                page: int = 1, size: int = 25, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return _run(S.view, db, _project(db, project_id), _template(), search, name, measuring, profile, coverage, page, size)


@router.get("/projects/{project_id}/master/download")
def master_download(project_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    data, filename, count = _run(S.export, db, _project(db, project_id), _template())
    return _download(data, filename, {"instruments": count})


@router.post("/projects/{project_id}/instruments/reviewed")
def reviewed(project_id: str, tag: str = Form(...), user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    _run(S.mark_reviewed, db, _project(db, project_id), tag)
    return {"ok": True}


@router.post("/projects/{project_id}/consolidate/preview")
def consolidate_preview(project_id: str, files: List[UploadFile] = File(...), user: User = Depends(get_current_user),
                        db: Session = Depends(get_db)):
    pid, t = _project(db, project_id), _template()
    if len(files) > _MAX_FILES:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Upload at most {_MAX_FILES} files at a time.")
    uploads = [(f.filename or "file.xlsx", f.file.read(21 * 1024 * 1024)) for f in files]
    return _run(S.consolidation_preview, db, pid, uploads, t, user.username)


@router.post("/projects/{project_id}/consolidate/{batch_id}/apply")
def consolidate_apply(project_id: str, batch_id: int, decisions: str = Form("{}"), user: User = Depends(get_current_user),
                      db: Session = Depends(get_db)):
    pid, t = _project(db, project_id), _template()
    try:
        chosen = json.loads(decisions)
        if not isinstance(chosen, dict):
            raise ValueError
    except ValueError:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="The decisions are not valid.")
    return _run(S.apply_batch, db, pid, batch_id, chosen, t, user.username)


@router.get("/projects/{project_id}/history")
def history(project_id: str, tag: str = "", field: str = "", user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return _run(S.history, db, _project(db, project_id), tag, field)
