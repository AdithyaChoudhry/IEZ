"""
Instrument List Generator router.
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
from ..models.list_generator import ListAnalyzeResponse, ListGenerateResponse, MissingReviewResponse
from ..services.list_review import missing_review_endpoint, parse_tba as _tba

# Import existing business logic
import sys
sys.path.insert(0, '/app')
from utils.template_processor import analyze_iodb_for_list, process_instrument_list
from utils.list_format import scale_note


router = APIRouter(prefix="/instrument-list", tags=["Instrument List"])
router.post("/missing", response_model=MissingReviewResponse)(missing_review_endpoint)

instrument_list_cache: dict = {}


@router.post("/analyze", response_model=ListAnalyzeResponse)
@off_main_loop
async def analyze_iodb(
    file: UploadFile = File(...),
    current_user: User = Depends(get_current_user),
):
    """Read the IODB file and return its columns, unique values, and a preview."""
    file_bytes = await file.read()
    analysis, err = analyze_iodb_for_list(io.BytesIO(file_bytes), "instrument_list")

    if err:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=err)

    return ListAnalyzeResponse(**analysis)


@router.post("/generate", response_model=ListGenerateResponse)
async def generate_instrument_list(
    iodb_file: UploadFile = File(...),
    template_file: Optional[UploadFile] = File(None),
    selected_columns: str = Form(...),  # JSON array of column names
    filters: str = Form("{}"),  # JSON object of {column: [values]}
    project_id: Optional[str] = Form(None),  # optional: register output in the project document registry
    cover_template_file: Optional[UploadFile] = File(None),  # optional custom cover sheet template (default: iEZ cover sheet)
    tba_columns: str = Form("[]"),  # JSON array of output columns whose blank cells are written as TBA
    current_user: User = Depends(get_current_user),
):
    tba = _tba(tba_columns)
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
    if template_file is not None:
        template_bytes = await template_file.read()
        template_buffer = io.BytesIO(template_bytes)

    layout: dict = {}
    out_bytes, filename, err = process_instrument_list(
        io.BytesIO(iodb_bytes),
        columns_list,
        filters=filters_dict if filters_dict else None,
        template_file=template_buffer,
        layout_report=layout,
        tba_columns=tba,
    )

    reg_params = {"selected_columns": columns_list, "filters": filters_dict}
    if tba:
        reg_params["tba_columns"] = tba
    if err:
        register_safe("failure", project_id=project_id, module="instrument_list", user=current_user.username,
                      error=err, source_bytes=iodb_bytes, source_filename=iodb_file.filename or "IODB.xlsx",
                      params=reg_params, template_bytes=template_bytes,
                      template_filename=template_file.filename if template_file is not None else None)
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=err)

    from .deliverables import finalize
    cover_tpl = await cover_template_file.read() if cover_template_file is not None else None
    list_sheet = "Instrument List" if template_bytes is not None else "Sheet1"
    out_bytes, filename, cover = await run_in_threadpool(partial(finalize, current_user.id, "instrument_list", project_id, out_bytes,
                                                                 filename, custom_template=cover_tpl, own_layout=(list_sheet,)))
    cache_key = f"{current_user.id}_instrument_list"
    instrument_list_cache[cache_key] = {"bytes": out_bytes, "filename": filename}

    registry = register_safe(
        "success", project_id=project_id, module="instrument_list", user=current_user.username,
        source_bytes=iodb_bytes, source_filename=iodb_file.filename or "IODB.xlsx",
        output_bytes=out_bytes, output_filename=filename, params=reg_params,
        template_bytes=template_bytes,
        template_filename=template_file.filename if template_file is not None else None,
    )

    message = " ".join(filter(None, ["Instrument List generated successfully", scale_note(layout)]))
    return ListGenerateResponse(filename=filename, message=message,
                                 registry=registry, cover=cover, tba_cells=layout.get("tba_cells", 0))


@router.get("/download")
async def download_instrument_list(current_user: User = Depends(get_current_user)):
    cache_key = f"{current_user.id}_instrument_list"
    cached = instrument_list_cache.get(cache_key)

    if not cached:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No instrument list found. Please generate it first.",
        )

    return StreamingResponse(
        io.BytesIO(cached["bytes"]),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename={cached['filename']}"},
    )
