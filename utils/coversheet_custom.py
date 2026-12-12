"""
coversheet_custom.py - user-defined mappings of an uploaded cover sheet template: {"name", "sheet", "cell", "value"}.

    clean_mappings(raw, wb, cover_sheet)   checked, normalised list (raises ValueError with a message for the user)
    anchor(sheets, sheet, cell)            the writable cell behind a reference (top-left cell of a merged range)

Nothing here writes to a workbook; utils.coversheet_excel_fill does.
"""
from __future__ import annotations

import re

from openpyxl.utils import column_index_from_string, get_column_letter

MAX_MAPPINGS = 500                       # a safety limit, far above what a cover sheet holds
MAX_ROW, MAX_COL = 2000, 256             # a cover sheet; a mistyped XFD1048576 must not create a million-row workbook
MAX_NAME, MAX_VALUE = 100, 32767         # 32767 = the longest text one Excel cell holds
_REF = re.compile(r"\$?([A-Z]{1,3})\$?([1-9]\d{0,6})")


def clean_mappings(raw, wb, cover_sheet: str) -> list[dict]:
    if raw in (None, ""):
        return []
    if not isinstance(raw, list) or not all(isinstance(m, dict) for m in raw):
        raise ValueError("The custom mappings are not readable.")
    if len(raw) > MAX_MAPPINGS:
        raise ValueError(f"At most {MAX_MAPPINGS} custom mappings are supported.")
    visible = [ws.title for ws in wb.worksheets if ws.sheet_state == "visible"]
    out = []
    for i, m in enumerate(raw, 1):
        name = " ".join(str(m.get("name") or "").split())
        label = name or f"Custom mapping {i}"
        if not name:
            raise ValueError(f"Custom mapping {i}: enter a mapping header name.")
        if len(name) > MAX_NAME:
            raise ValueError(f"{label[:40]}: the mapping header name is longer than {MAX_NAME} characters.")
        sheet = str(m.get("sheet") or cover_sheet)
        if sheet not in visible and sheet != cover_sheet:
            raise ValueError(f"{label}: worksheet '{sheet}' was not found in the template.")
        ref = str(m.get("cell") or "").strip().upper()
        hit = _REF.fullmatch(ref)
        if not hit:
            raise ValueError(f"{label}: '{ref}' is not a single cell reference such as M23." if ref else f"{label}: choose the target cell.")
        col, row = column_index_from_string(hit.group(1)), int(hit.group(2))
        if row > MAX_ROW or col > MAX_COL:
            raise ValueError(f"{label}: {ref} is beyond {get_column_letter(MAX_COL)}{MAX_ROW}, the largest cell a cover sheet may use.")
        value = str(m.get("value") if m.get("value") is not None else "").strip()
        if not value:
            raise ValueError(f"{label}: enter the value, or remove the mapping.")
        if len(value) > MAX_VALUE:
            raise ValueError(f"{label}: the value is longer than one Excel cell can hold.")
        out.append({"name": name, "sheet": sheet, "cell": f"{get_column_letter(col)}{row}", "value": value})
    return out


def anchor(sheets: dict, wb, sheet: str, cell: str) -> str:
    """`sheets`: cache of merge-aware accessors, filled here."""
    from .coversheet_template_analyzer import Sheet, _rc
    if sheet not in sheets:
        sheets[sheet] = Sheet(wb[sheet])
    return sheets[sheet].coord(*_rc(cell))
