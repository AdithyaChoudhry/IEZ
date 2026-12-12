"""
I/O List Generator router.
"""
from fastapi.concurrency import run_in_threadpool
from fastapi import APIRouter, Depends, HTTPException, UploadFile, File, Form, status
from fastapi.responses import StreamingResponse
from typing import Optional
import io
import json
from functools import partial

from ..offload import off_main_loop
from ..deps import get_current_user
from ..auth.models import User
from ..services.document_registry import register_safe
from ..models.list_generator import (ListAnalyzeResponse, ListGenerateResponse, CompositionResponse, CompositionSheet,
                                     BasisPreviewResponse, MissingReviewResponse)
from ..services.list_review import missing_review_endpoint, parse_tba as _tba
from ..services import io_list_cover

# Import existing business logic
import sys
sys.path.insert(0, '/app')
from utils.template_processor import analyze_iodb_for_list, process_io_list
from utils import workbook_assembly as wa
from utils.file_handler import read_iodb
from utils.list_missing import read_list_iodb
from utils.io_list_basis import build_basis
from utils.io_list_builder import build_io_list_document
from utils.io_list_pagination import combine, render_sections, visible_sheets
from utils.io_summary import build_io_summary, summary_diagnostics
from utils import deliverable_output as DO
from utils.io_list_document import STANDARD_TEMPLATE
from utils.generators import _apply_column_filters
from utils.list_format import scale_note

STANDARD_TEMPLATE_NAME = "IO_List_Standard_Template.xlsx"


router = APIRouter(prefix="/io-list", tags=["I/O List"])
router.post("/missing", response_model=MissingReviewResponse)(missing_review_endpoint)

io_list_cache: dict = {}


@router.post("/analyze", response_model=ListAnalyzeResponse)
@off_main_loop
async def analyze_iodb(
    file: UploadFile = File(...),
    current_user: User = Depends(get_current_user),
):
    """Read the IODB file and return its columns, unique values, and a preview."""
    file_bytes = await file.read()
    analysis, err = analyze_iodb_for_list(io.BytesIO(file_bytes), "io_list")

    if err:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=err)

    return ListAnalyzeResponse(**analysis)


def _composition(template_bytes: Optional[bytes], mode: str) -> list[dict]:
    """Sheets of the output workbook for this template + mode (same plan the generator is checked against)."""
    tmpl = wa.template_sheets(template_bytes) if template_bytes else []
    hidden = {t["name"]: t["hidden"] for t in tmpl}
    names = wa.plan_sheets([t["name"] for t in tmpl], "IO List" if template_bytes else "Sheet1", wa.IO_SUMMARY_SHEET, mode, False)
    out = []
    for n in names:
        kind = "summary" if n == wa.IO_SUMMARY_SHEET else ("generated" if n == ("IO List" if template_bytes else "Sheet1") else "template")
        out.append({"name": n, "hidden": hidden.get(n, False), "kind": kind})
    return out


@router.post("/composition", response_model=CompositionResponse)
@off_main_loop
async def io_list_composition(
    template_file: Optional[UploadFile] = File(None),
    output_mode: str = Form(wa.WITHOUT_SUMMARY),
    current_user: User = Depends(get_current_user),
):
    """Preview of the output workbook: every template sheet + IO List (+ IO Summary when selected)."""
    try:
        mode = wa.normalize_mode(output_mode)
        data = await template_file.read() if template_file is not None else STANDARD_TEMPLATE.read_bytes()
        return CompositionResponse(output_mode=mode, sheets=[CompositionSheet(**s) for s in _composition(data, mode)])
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Could not read the template: {e}")


def _json(text: str, what: str) -> dict:
    try:
        v = json.loads(text) if text and text.strip() else {}
        if not isinstance(v, dict):
            raise ValueError("not an object")
        return v
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Invalid {what}: {e}")


@router.post("/basis", response_model=BasisPreviewResponse)
async def preview_io_basis(
    iodb_file: UploadFile = File(...),
    filters: str = Form("{}"),
    basis_overrides: str = Form("{}"),
    basis_names: str = Form("{}"),
    current_user: User = Depends(get_current_user),
):
    """The IO_BASIS classes found in the IODB (same rows as the I/O List: the filters apply) with their representative loops and review status."""
    df, err = read_iodb(io.BytesIO(await iodb_file.read()))
    if err:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Failed to read IODB: {err}")
    flt = _json(filters, "filters")
    res = await run_in_threadpool(lambda: build_basis(_apply_column_filters(df, flt or None), _json(basis_overrides, "basis_overrides"),
                                                      _json(basis_names, "basis_names")))
    return BasisPreviewResponse(classes=res.review_rows(with_preview=True), issues=res.issues, stats=res.stats, error=res.error)


def _standard_pdf(workbook: bytes) -> bytes:
    """The standard document as PDF when none was kept from generation: its own print settings, sheet by sheet (mixed A3 / A4)."""
    sections = render_sections(workbook)
    return combine([(n, sections[n]) for n in visible_sheets(workbook)])


def _summary_report(iodb_bytes: bytes, filters: dict) -> Optional[dict]:
    """With an uploaded template: only the records the I/O Summary does not count are reported."""
    df, err = read_iodb(io.BytesIO(iodb_bytes))
    if err:
        return None
    filtered = _apply_column_filters(df, filters or None)
    summary = summary_diagnostics(filtered, build_io_summary(filtered))
    return {"summary": summary, "warnings": [summary["message"]] if summary["excluded"] else []}


@router.post("/generate", response_model=ListGenerateResponse)
async def generate_io_list(
    iodb_file: UploadFile = File(...),
    template_file: Optional[UploadFile] = File(None),
    selected_columns: str = Form(...),  # JSON array of column names
    filters: str = Form("{}"),  # JSON object of {column: [values]}
    project_id: Optional[str] = Form(None),  # optional: register output in the project document registry
    cover_template_file: Optional[UploadFile] = File(None),  # optional custom cover sheet template (default: iEZ cover sheet)
    output_mode: str = Form(wa.WITHOUT_SUMMARY),  # WITHOUT_SUMMARY | WITH_SUMMARY
    basis_overrides: str = Form("{}"),            # {class key: representative loop number} chosen in the IO_BASIS review
    basis_names: str = Form("{}"),                # {class key: EQUIPMENT wording} edited in the IO_BASIS review
    location: str = Form(""),                     # document LOCATION for the headers, used when the linked cover sheet states none
    tba_columns: str = Form("[]"),                # JSON array of output columns whose blank cells are written as TBA
    current_user: User = Depends(get_current_user),
):
    tba = _tba(tba_columns)
    try:
        output_mode = wa.normalize_mode(output_mode)
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    try:
        columns_list = json.loads(selected_columns)
        if not columns_list:
            raise ValueError("Empty column selection")
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid selected_columns format: {e}",
        )

    try:
        filters_dict = json.loads(filters) if filters else {}
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid filters format: {e}",
        )

    iodb_bytes = await iodb_file.read()
    template_buffer = None
    template_bytes = None
    standard = template_file is None                      # no template uploaded: the stored iEZ standard I/O List template is used
    cover_tpl = await cover_template_file.read() if cover_template_file is not None else None
    snapshot, basis_report, composed = None, None, None
    layout: dict = {}
    from .deliverables import finalize, _pdf_slot
    if standard:
        template_bytes = STANDARD_TEMPLATE.read_bytes()
        df, written, rerr = await run_in_threadpool(read_list_iodb, io.BytesIO(iodb_bytes))
        if rerr:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Failed to read IODB: {rerr}")
        # one consistent snapshot of the linked cover sheet for the whole request (headers, revision history and the inserted cover)
        snapshot = await run_in_threadpool(io_list_cover.snapshot, project_id, cover_tpl)
        overrides, names = _json(basis_overrides, "basis_overrides"), _json(basis_names, "basis_names")
        renderer = partial(render_sections, lock=_pdf_slot)
        out_bytes, filename, err, basis_report = await run_in_threadpool(partial(
            build_io_list_document, df, columns_list, filters_dict if filters_dict else None, output_mode, snapshot["cover"],
            overrides, names, renderer=renderer, location=location, tba_columns=tba, written=written))
    else:
        template_bytes = await template_file.read()
        template_buffer = io.BytesIO(template_bytes)
        out_bytes, filename, err = process_io_list(
            io.BytesIO(iodb_bytes),
            columns_list,
            filters=filters_dict if filters_dict else None,
            template_file=template_buffer,
            output_mode=output_mode,
            layout_report=layout,
            tba_columns=tba,
        )

    reg_params = {"selected_columns": columns_list, "filters": filters_dict, "output_mode": output_mode}
    if standard:
        reg_params.update(standard_template=True, location=location, basis_overrides=_json(basis_overrides, "basis_overrides"),
                          basis_names=_json(basis_names, "basis_names"))
    if tba:
        reg_params["tba_columns"] = tba
    tba_cells = (basis_report or {}).get("tba_cells", 0) if standard else layout.get("tba_cells", 0)
    if err:
        register_safe("failure", project_id=project_id, module="io_list", user=current_user.username,
                      error=err, source_bytes=iodb_bytes, source_filename=iodb_file.filename or "IODB.xlsx",
                      params=reg_params, template_bytes=template_bytes,
                      template_filename=template_file.filename if template_file is not None else STANDARD_TEMPLATE_NAME)
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=err)

    # The downloaded workbook must be exactly what the preview promised.
    planned = [s["name"] for s in _composition(template_bytes, output_mode)]
    cover_sheet = None
    if standard:                                               # the standard document arrives with its cover sheet already first
        first = wa.composition_of(out_bytes)[0]
        if DO._key(first) in DO.COVER_SHEET_NAMES:
            cover_sheet, planned = first, [first] + planned
    mismatch = wa.check_composition(out_bytes, planned)
    if mismatch:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=mismatch)

    if standard:
        composed = {"bytes": out_bytes, "cover_sheet": cover_sheet, "pdf": basis_report.pop("_pdf", None), "renderer": _standard_pdf}
    elif output_mode == wa.WITH_SUMMARY:
        basis_report = await run_in_threadpool(_summary_report, iodb_bytes, filters_dict)
    out_bytes, filename, cover = await run_in_threadpool(partial(finalize, current_user.id, "io_list", project_id, out_bytes,
                                                         filename, custom_template=cover_tpl, snapshot=snapshot, composed=composed,
                                                         own_layout=() if standard else ("IO List",)))
    if cover.get("cover_sheet") and cover["cover_sheet"] not in planned:
        planned = [cover["cover_sheet"]] + planned
    cache_key = f"{current_user.id}_io_list"
    io_list_cache[cache_key] = {"bytes": out_bytes, "filename": filename}      # replaces any earlier run (no stale summary)

    registry = register_safe(
        "success", project_id=project_id, module="io_list", user=current_user.username,
        source_bytes=iodb_bytes, source_filename=iodb_file.filename or "IODB.xlsx",
        output_bytes=out_bytes, output_filename=filename, params=reg_params,
        template_bytes=template_bytes,
        template_filename=template_file.filename if template_file is not None else STANDARD_TEMPLATE_NAME,
    )

    # the standard document reports a very small print size among its warnings; with an uploaded template it is added to the message
    message = " ".join(filter(None, ["I/O List generated successfully", "" if standard else scale_note(layout)]))
    return ListGenerateResponse(filename=filename, message=message,
                                 registry=registry, output_mode=output_mode, sheets=planned, cover=cover, basis=basis_report,
                                 tba_cells=tba_cells)


@router.get("/download")
async def download_io_list(current_user: User = Depends(get_current_user)):
    cache_key = f"{current_user.id}_io_list"
    cached = io_list_cache.get(cache_key)

    if not cached:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No I/O list found. Please generate it first.",
        )

    return StreamingResponse(
        io.BytesIO(cached["bytes"]),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename={cached['filename']}"},
    )
