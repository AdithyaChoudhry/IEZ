"""
coversheet_mapping_view.py - what the Visual Cell Mapping screen needs to show an uploaded cover sheet template.

    template_view(bytes, sheet)     layout of one sheet from A1: cells, column / row edges, merged ranges, pictures,
                                    plus which cells hold text or formulas
    printed_view(bytes, sheet)      the sheet as it prints (PNG), for shapes the on-screen grid cannot draw

The template is only read. The layout is the same model the cover sheet preview and the fallback PDF are drawn from.
"""
from __future__ import annotations

import base64
import hashlib
import io
import json
import re
import zipfile
from typing import Optional

import openpyxl
from openpyxl.utils import get_column_letter

from .coversheet_excel_fill import formula_text
from .coversheet_render import RenderError, _used_range, render_pdf, sheet_model
from .coversheet_template_analyzer import TemplateError, Sheet, pick_sheet

MAX_ROWS, MAX_COLS = 200, 60
_PAD_ROWS, _PAD_COLS = 3, 2                      # empty cells beside the form can be chosen too
_SHAPE = re.compile(rb"<(?:xdr:)?(?:sp|cxnSp|grpSp)[\s>]")


def _has_shapes(data: bytes) -> bool:
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
        return any(_SHAPE.search(z.read(n)) for n in z.namelist() if re.match(r"xl/drawings/[^/]+\.xml$", n))
    except Exception:
        return False


def template_view(data: bytes, sheet: Optional[str] = None) -> dict:
    try:
        wb = openpyxl.load_workbook(io.BytesIO(data))
    except Exception as exc:
        raise TemplateError("The uploaded file is not a readable Excel workbook (.xlsx/.xlsm).") from exc
    ws = pick_sheet(wb, sheet or None)
    _r1, _c1, last_r, last_c = _used_range(ws)
    for rng in ws.merged_cells.ranges:
        last_r, last_c = max(last_r, rng.max_row), max(last_c, rng.max_col)
    rows, cols = min(MAX_ROWS, last_r + _PAD_ROWS), min(MAX_COLS, last_c + _PAD_COLS)
    model = sheet_model(data, ws.title, bounds=(1, 1, rows, cols))
    merges = sorted([m.min_row, m.min_col, m.max_row, m.max_col] for m in ws.merged_cells.ranges
                    if m.min_row <= rows and m.min_col <= cols)
    sh = Sheet(ws)
    texts, formulas = {}, []
    for r in range(1, rows + 1):
        for c in range(1, cols + 1):
            if not sh.is_anchor(r, c):
                continue
            v = ws.cell(r, c).value
            if v is None or str(v).strip() == "":
                continue
            ref = f"{get_column_letter(c)}{r}"
            formula = formula_text(v)
            if formula:
                formulas.append(ref)
            texts[ref] = (formula or str(v))[:200]
    shape = json.dumps([ws.title, merges, sorted(texts)], separators=(",", ":"))
    return {
        "sheet": ws.title,
        "sheets": [s.title for s in wb.worksheets if s.sheet_state == "visible"],
        "rows": rows, "cols": cols,
        "model": model,
        "merges": merges,
        "texts": texts,
        "formulas": formulas,
        "protected": bool(ws.protection and ws.protection.sheet),
        "has_shapes": _has_shapes(data),
        "fingerprint": hashlib.sha256(shape.encode()).hexdigest()[:16],
    }


def printed_view(data: bytes, sheet: str) -> dict:
    """The sheet as printed: LibreOffice when present (draws shapes and WordArt), else the built-in renderer."""
    import pypdfium2
    from .io_list_pagination import _PDFIUM
    wb = openpyxl.load_workbook(io.BytesIO(data))
    if sheet not in wb.sheetnames:
        raise TemplateError(f"Sheet '{sheet}' was not found in the uploaded template.")
    pdf, engine = render_pdf(data, sheet)
    pages = []
    with _PDFIUM:
        doc = pypdfium2.PdfDocument(pdf)
        try:
            for i in range(min(len(doc), 3)):
                image = doc[i].render(scale=1.6).to_pil()
                buf = io.BytesIO()
                image.save(buf, "PNG")
                pages.append(base64.b64encode(buf.getvalue()).decode())
        finally:
            doc.close()
    if not pages:
        raise RenderError("The printed view is empty.")
    return {"pages": pages, "engine": engine}
