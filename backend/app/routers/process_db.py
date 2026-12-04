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
import zipfile
from typing import List, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from ..auth.models import User
from ..deps import get_current_user, get_db
from ..models.document_registry import Project

sys.path.insert(0, '/app')
from ..services import process_db as S  # noqa: E402
from ..services import process_db_lifecycle as L  # noqa: E402
from ..services import process_db_state as State  # noqa: E402
from utils.process_db import restore as Restore  # noqa: E402
from utils.process_db import workbook as W  # noqa: E402
from utils.process_db.instruments import IodbError, analyze_iodb, type_listing  # noqa: E402
from utils.process_db.template import TemplateError, load_template  # noqa: E402

router = APIRouter(prefix="/process-db", tags=["Process Data Management"])

_PROJECT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,39}$")
_XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
_MAX_IODB = 40 * 1024 * 1024
_MAX_FILES = 40
_ZIP = "application/zip"
_OUTPUTS = ("combined", "separate", "both")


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


def _download(data: bytes, filename: str, extra: Optional[dict] = None, media: str = _XLSX) -> StreamingResponse:
    headers = {"Content-Disposition": f'attachment; filename="{filename}"', "Content-Length": str(len(data)),
               "Access-Control-Expose-Headers": "Content-Disposition, X-Process-Db", "Cache-Control": "no-store"}
    if extra:
        headers["X-Process-Db"] = json.dumps(extra)
    return StreamingResponse(io.BytesIO(data), media_type=media, headers=headers)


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


def _sheet(t, chosen: list, columns: list, extras: set, existing: dict, meta: dict, shade: bool) -> tuple[bytes, int]:
    """One requisition workbook for these instruments -> (file, existing values written into it)."""
    rows, shaded, filled = [], set(), 0
    for n, x in enumerate(chosen, 1):
        row = {t.standard[0]: n, **x.standard}
        held = existing.get(x.tag_key, {}).get("values", {})
        for h in columns[len(t.standard):]:
            if h in held:
                row[h] = held[h]
                filled += 1
        if shade and x.profile:                              # shade what does not apply to this instrument's profile
            mapped = set(t.profiles[x.profile].fields) | extras
            shaded |= {(n - 1, h) for h in columns[len(t.standard):] if h not in mapped}
        rows.append(row)
    return W.build(t, columns, rows, shaded, meta=meta), filled


def _file_name(t, key: str) -> str:
    p = t.profiles[key]
    return "Process_DB_" + W.slug(f"{p.measuring} {p.name}")


@router.post("/requisition")
def requisition(iodb_file: UploadFile = File(...), selection: str = Form(...), project_id: str = Form(""),
                user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """
    selection = {"all": bool, "profiles": [key], "tags": [tag] | null, "additional": [heading], "excluded": [heading],
                 "output": "combined" | "separate" | "both", "include_existing": bool, "acknowledge_provisional": bool}
    -> "combined": one workbook; "separate": a ZIP with one workbook per instrument type; "both": a ZIP with all of them.
    Every workbook has one sheet, PROCESS_DB. Nothing stored is changed.
    """
    t = _template()
    try:
        sel = json.loads(selection)
        everything = bool(sel.get("all"))
        keys = [str(k) for k in sel.get("profiles") or []]
        tags = sel.get("tags")
        extra = [str(h) for h in sel.get("additional") or []]
        left_out = [str(h) for h in sel.get("excluded") or []]
        output = str(sel.get("output") or "combined")
    except (ValueError, AttributeError, TypeError):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="The selection is not valid.")
    if output not in _OUTPUTS:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Choose combined, separate or both output files.")
    a = _analysis(_iodb(iodb_file), t)
    unknown = [k for k in keys if k not in t.profiles]
    if unknown:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Unknown instrument profile: {', '.join(unknown)}.")
    bad = [h for h in [*extra, *left_out] if t.heading(h) is None]
    if bad:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Not a master Process DB column: {', '.join(bad)}.")
    extras = {t.heading(h) for h in extra}
    excluded = set() if everything else {t.heading(h) for h in left_out}
    if excluded & set(t.standard):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="The standard columns A-N cannot be removed.")
    if everything:
        chosen = a.instruments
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
    if not chosen:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="No eligible instrument is selected: nothing to generate.")
    used = [k for k in t.profiles if any(x.profile == k for x in chosen)]
    provisional = [t.profiles[k].label for k in used if t.profiles[k].provisional]
    if provisional and not sel.get("acknowledge_provisional"):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=
                            "These mappings are provisional and need engineering review; acknowledge it to generate: " + ", ".join(provisional) + ".")
    existing: dict = {}
    if sel.get("include_existing"):
        pid = _project(db, project_id)
        existing = S.snapshot(db, _run(S.require_master, db, pid))
    pid = project_id.strip() if _PROJECT.match(project_id.strip() or "-") else ""
    meta = {"kind": "requisition", "template": t.version, "project": pid, "extra": sorted(extras)}

    def mapped(profile_keys) -> list:
        fields = {h for k in profile_keys for h in t.profiles[k].fields} - excluded
        return t.ordered([*t.standard, *fields, *extras])

    files, filled, combined_columns = [], None, None
    if output in ("combined", "both"):
        columns = t.headings if everything else mapped(keys)
        if everything:
            name = "Process_DB_All_Instruments"
        elif len(used) == 1:
            name = _file_name(t, used[0]) + ("_Combined" if output == "both" else "")
        else:
            name = f"Process_DB_Selected_{len(used)}_Instrument_Types"
        data, filled = _sheet(t, chosen, columns, extras, existing, {**meta, "profiles": ["all"] if everything else used},
                              shade=everything or len(keys) > 1)
        files.append((name + ".xlsx", data))
        combined_columns = len(columns)
    if output in ("separate", "both"):
        count = 0
        groups = [(_file_name(t, k), [x for x in chosen if x.profile == k], mapped([k]), [k]) for k in used]
        rest = [x for x in chosen if not x.profile]                      # only with Select All: no mapping, so every column
        if rest:
            groups.append(("Process_DB_Instruments_Without_Profile", rest, t.headings, []))
        for name, members, columns, profile_keys in groups:
            data, n = _sheet(t, members, columns, extras, existing, {**meta, "profiles": profile_keys}, shade=False)
            files.append((name + ".xlsx", data))
            count += n
        filled = count if filled is None else filled
    info = {"instruments": len(chosen), "columns": combined_columns, "existing_values": filled, "provisional": len(provisional),
            "files": len(files)}
    if output == "combined":
        return _download(files[0][1], files[0][0], info)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in files:
            z.writestr(name, data)
    scope = "All_Instruments" if everything else f"{len(used)}_Instrument_Types"
    kind = "Separate" if output == "separate" else "Combined_and_Separate"
    return _download(buf.getvalue(), f"Process_DB_{kind}_{scope}.zip", info, media=_ZIP)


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


@router.post("/projects/{project_id}/rebuild")
def rebuild(project_id: str, iodb_file: UploadFile = File(...), base_version: int = Form(...), confirm: str = Form(""),
            user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Start afresh: remove the project's Master Process DB and build a new one from this IODB (confirm = the project ID)."""
    pid, t = _project(db, project_id), _template()
    a = _analysis(_iodb(iodb_file), t)                       # an unreadable IODB stops here: nothing is removed
    return _run(S.rebuild, db, pid, a, t, iodb_file.filename or "IODB.xlsx", base_version, confirm, user.username)


@router.get("/projects/{project_id}/master")
def master_view(project_id: str, search: str = "", name: str = "", measuring: str = "", profile: str = "", coverage: str = "",
                page: int = 1, size: int = 25, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return _run(S.view, db, _project(db, project_id), _template(), search, name, measuring, profile, coverage, page, size)


@router.get("/projects/{project_id}/master/download")
def master_download(project_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    pid = _project(db, project_id)
    data, filename, count = _run(S.export, db, pid, _template())
    return _download(data, filename, {"instruments": count, "version": State.token(db, pid)})


@router.post("/projects/{project_id}/instruments/reviewed")
def reviewed(project_id: str, tag: str = Form(...), user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    _run(S.mark_reviewed, db, _project(db, project_id), tag)
    return {"ok": True}


@router.post("/projects/{project_id}/consolidate/preview")
def consolidate_preview(project_id: str, files: List[UploadFile] = File(...), database_id: str = Form(""),
                        user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    pid, t = _project(db, project_id), _template()
    _same_database(db, pid, database_id)
    if len(files) > _MAX_FILES:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Upload at most {_MAX_FILES} files at a time.")
    uploads = [(f.filename or "file.xlsx", f.file.read(21 * 1024 * 1024)) for f in files]
    return _run(S.consolidation_preview, db, pid, uploads, t, user.username)


@router.post("/projects/{project_id}/consolidate/{batch_id}/apply")
def consolidate_apply(project_id: str, batch_id: int, decisions: str = Form("{}"), base_version: Optional[int] = Form(None),
                      user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    pid, t = _project(db, project_id), _template()
    if base_version is not None and State.token(db, pid) != base_version:      # the database was changed, replaced or reset
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=L.CHANGED)
    try:
        chosen = json.loads(decisions)
        if not isinstance(chosen, dict):
            raise ValueError
    except ValueError:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="The decisions are not valid.")
    try:
        return _run(S.apply_batch, db, pid, batch_id, chosen, t, user.username)
    except HTTPException:
        raise
    except Exception as exc:                                               # the transaction was rolled back
        db.rollback()
        try:
            State.audit(db, pid, "process_db_save_failed", user.username, operation="consolidation", error=type(exc).__name__)
            db.commit()
        except Exception:
            db.rollback()
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=L.SAVE_FAILED)


@router.get("/projects/{project_id}/history")
def history(project_id: str, tag: str = "", field: str = "", user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return _run(S.history, db, _project(db, project_id), tag, field)


# ── database lifecycle: create, restore from a workbook, reset ────────────────────────────────────────────────
def _same_database(db: Session, pid: str, database_id: str) -> None:
    """A screen that names the database it is working on is refused once that database is no longer the active one."""
    if not database_id:
        return
    m = S.get_master(db, pid)
    if m is None or State.describe(db, m)["id"] != database_id:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=L.CHANGED)


def _active(db: Session, pid: str, t) -> Optional[dict]:
    st = S.status(db, pid, t)
    if not st["initialised"]:
        return None
    return {"instruments": st["instruments"], "with_data": st["with_data"], "source_filename": st["database"]["source_filename"]}


@router.post("/projects/{project_id}/create/preview")
def create_preview(project_id: str, iodb_file: UploadFile = File(...), user: User = Depends(get_current_user),
                   db: Session = Depends(get_db)):
    """What a new database built from this IODB would hold. Nothing is changed."""
    pid, t = _project(db, project_id), _template()
    name = iodb_file.filename or "IODB.xlsx"
    a = _analysis(_iodb(iodb_file), t)
    return {"filename": name, "sha256": a.sha256, "base_version": State.token(db, pid), "instruments": len(a.instruments),
            "without_profile": sum(1 for x in a.instruments if not x.profile), "summary": a.summary, "notes": a.notes,
            "review": a.review[:200], "active": _active(db, pid, t)}


@router.post("/projects/{project_id}/create")
def create(project_id: str, iodb_file: UploadFile = File(...), base_version: int = Form(...), iodb_sha256: str = Form(...),
           replace: bool = Form(False), user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    pid, t = _project(db, project_id), _template()
    name = iodb_file.filename or "IODB.xlsx"
    a = _analysis(_iodb(iodb_file), t)
    if a.sha256 != iodb_sha256:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="This is not the IODB that was reviewed. Review it again.")
    done = _run(L.create_from_iodb, db, pid, a, t, name, base_version, replace, user.username)
    done["message"] = ("Master Process DB replaced successfully." if done["replaced"]
                       else "New Master Process DB created and saved successfully.")
    return done


def _inspect(file: UploadFile, t, pid: str, sheet: str) -> tuple[dict, bytes]:
    data = file.file.read(21 * 1024 * 1024)
    name = re.sub(r"[^\w .()\[\]&+,-]", "_", (file.filename or "Process_DB.xlsx").replace("\\", "/").split("/")[-1])[:200]
    try:
        return Restore.inspect(data, name, t, pid, sheet), data
    except W.WorkbookError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))


@router.post("/projects/{project_id}/restore/preview")
def restore_preview(project_id: str, file: UploadFile = File(...), sheet: str = Form(""),
                    user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """The import review of a Process DB workbook. The active database is not touched."""
    pid, t = _project(db, project_id), _template()
    found, _ = _inspect(file, t, pid, sheet)
    return {**Restore.review_of(found, t), "base_version": State.token(db, pid), "active": _active(db, pid, t)}


@router.post("/projects/{project_id}/restore")
def restore(project_id: str, file: UploadFile = File(...), sheet: str = Form(""), base_version: int = Form(...),
            sha256: str = Form(...), replace: bool = Form(False), acknowledged: bool = Form(False),
            user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    pid, t = _project(db, project_id), _template()
    found, data = _inspect(file, t, pid, sheet)
    if found["sha256"] != sha256 or found["needs_sheet"]:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="This is not the workbook that was reviewed. Review it again.")
    done = _run(L.restore, db, pid, found, data, t, base_version, replace, acknowledged, user.username)
    done["message"] = ("Master Process DB replaced successfully." if done["replaced"]
                       else "Existing Process DB restored and saved successfully.")
    return done


@router.post("/projects/{project_id}/reset")
def reset(project_id: str, base_version: int = Form(...), user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return _run(L.reset, db, _project(db, project_id), base_version, user.username)
