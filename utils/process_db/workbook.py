"""
PROCESS_DB workbooks: written with the template's own formatting (one sheet, only the selected columns, no gaps) and read back.
Nothing in an uploaded workbook is executed: cell values only are read (formulas through the results saved in the file).
"""
from __future__ import annotations

import io
import json
import math
import re
import threading
import zipfile
from copy import copy
from datetime import date, datetime, time
from typing import Any, Iterable, Optional
from xml.etree import ElementTree as ET

import openpyxl
from openpyxl.packaging.custom import StringProperty
from openpyxl.styles import Alignment, Border, PatternFill, Protection, Side
from openpyxl.utils import get_column_letter

from utils import fast_style  # noqa: F401  (makes openpyxl open merged sheets quickly)

from .template import SHEET, Template, norm
from .units import NEW_DENSITY, OLD_DENSITY, density_from_kg_cm3

_IDENTITY_FILL = PatternFill("solid", fgColor="FFF2F2F2")                 # columns A-N: taken from the IODB
_NOT_APPLICABLE_FILL = PatternFill("lightUp", fgColor="FFBFBFBF", bgColor="FFE7E6E6")
_CENTRE = Alignment(horizontal="center", vertical="center", wrap_text=True)     # every cell of a generated workbook
_EDGE = Side(style="thin", color="FF808080")
_BORDER = Border(left=_EDGE, right=_EDGE, top=_EDGE, bottom=_EDGE)
_MAX_FILE = 20 * 1024 * 1024
_MAX_UNPACKED = 200 * 1024 * 1024
_MAX_ROWS = 20000
_META = "iez_"
_source_lock = threading.Lock()
_source: dict = {}


class WorkbookError(Exception):
    """An uploaded file cannot be used; the message says why."""


def _template_sheet(t: Template):
    with _source_lock:
        if t.version not in _source:
            _source.clear()
            ws = openpyxl.load_workbook(io.BytesIO(t.data))[SHEET]
            widths = {}
            for letter, dim in ws.column_dimensions.items():
                lo = dim.min or openpyxl.utils.column_index_from_string(letter)
                for c in range(lo, (dim.max or lo) + 1):
                    widths[c] = dim.width
            _source[t.version] = (ws, widths)
        return _source[t.version]


def _look(cell, source) -> None:
    if source.has_style:
        cell.font, cell.border, cell.fill = copy(source.font), copy(source.border), copy(source.fill)
        cell.alignment, cell.number_format, cell.protection = copy(source.alignment), source.number_format, copy(source.protection)


def _lines(value: Any, width: float) -> int:
    """How many lines a wrapped value needs in a column of this width (an estimate on the generous side)."""
    room = max(1, int(width) - 2)
    return sum(max(1, math.ceil(len(part) / room)) for part in str(value).split("\n"))


def _put(cell, value: Any) -> None:
    if value is None or value == "":
        return
    cell.value = value
    if isinstance(value, str):
        cell.data_type = "s"                                        # text stays text: "=..." is never turned into a formula


def build(t: Template, columns: list, rows: list, not_applicable: Optional[set] = None, meta: Optional[dict] = None) -> bytes:
    """
    One worksheet PROCESS_DB with `columns` (master headings; written in master order) and one row per entry of `rows`
    ({heading: value}). `not_applicable`: {(row index, heading)} shaded cells. `meta` is kept in the file properties.
    """
    src, widths = _template_sheet(t)
    columns = t.ordered(columns)
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = SHEET
    head = t.header_row
    for j, name in enumerate(columns, 1):
        c = t.column_of[name]
        ws.column_dimensions[get_column_letter(j)].width = widths.get(c) or 19
        for r in range(1, head):
            _look(ws.cell(r, j), src.cell(r, 1 if r < head - 1 else c))
        _look(ws.cell(head, j), src.cell(head, c))
        _put(ws.cell(head, j), name)
    for r in range(1, head + 1):
        if src.row_dimensions[r].height:
            ws.row_dimensions[r].height = src.row_dimensions[r].height
    last = len(columns)
    split = min(5, last)
    for r in range(1, head - 1):                                    # centred title over A-E: on screen and on page 1 when opened
        _put(ws.cell(r, 1), src.cell(r, 1).value)
        for first, end in ((1, split), (split + 1, last)):
            if end > first:
                ws.merge_cells(start_row=r, start_column=first, end_row=r, end_column=end)
    if head > 1:                                                    # group headings over the columns that are present
        start = 1
        while start <= last:
            group = t.group_of.get(columns[start - 1], "")
            end = start
            while end < last and t.group_of.get(columns[end], "") == group:
                end += 1
            first = next(c for h, c in t.column_of.items() if t.group_of.get(h, "") == group)
            _look(ws.cell(head - 1, start), src.cell(head - 1, first))
            _put(ws.cell(head - 1, start), group)
            if end > start:
                ws.merge_cells(start_row=head - 1, start_column=start, end_row=head - 1, end_column=end)
            start = end + 1

    standard = set(t.standard)
    na = not_applicable or set()
    height = src.row_dimensions[head + 1].height
    looks: dict = {}
    sizes = [widths.get(t.column_of[name]) or 19 for name in columns]
    for i, row in enumerate(rows):
        r = head + 1 + i
        if height:
            tallest = max((_lines(row[name], sizes[j]) for j, name in enumerate(columns) if row.get(name) not in (None, "")), default=1)
            ws.row_dimensions[r].height = max(height, 15 * tallest + 4)
        for j, name in enumerate(columns, 1):
            cell = ws.cell(r, j)
            key = (j, (i, name) in na)
            if key not in looks:
                _look(cell, src.cell(head + 1, t.column_of[name]))
                if name in standard:
                    cell.fill, cell.number_format = _IDENTITY_FILL, "General" if name == t.standard[0] else "@"
                    cell.protection = Protection(locked=True)
                else:
                    cell.protection = Protection(locked=False)          # process data is entered here
                    if key[1]:
                        cell.fill = _NOT_APPLICABLE_FILL
                cell.alignment, cell.border = _CENTRE, _BORDER
                looks[key] = cell._style
            else:
                cell._style = copy(looks[key])
            _put(cell, row.get(name))
    for r in range(1, head + 1):                                    # title, group and heading cells, merged ones included
        for j in range(1, last + 1):
            cell = ws.cell(r, j)
            cell.alignment, cell.border = _CENTRE, _BORDER
    bottom = head + max(1, len(rows))
    ws.freeze_panes = src.freeze_panes or f"A{head + 1}"
    ws.auto_filter.ref = f"A{head}:{get_column_letter(last)}{bottom}"
    ws.sheet_view.showGridLines = src.sheet_view.showGridLines
    ws.sheet_view.zoomScale = src.sheet_view.zoomScale
    ws.print_title_rows = f"1:{head}"
    # protection is a convenience against accidental edits of A-N; the consolidator checks them itself
    ws.protection.sheet = True
    ws.protection.formatColumns = ws.protection.formatRows = ws.protection.autoFilter = False
    for key, value in (meta or {}).items():
        text = value if isinstance(value, str) else json.dumps(value, separators=(",", ":"))
        for n in range(0, max(1, len(text)), 250):                  # file properties hold at most 255 characters each
            wb.custom_doc_props.append(StringProperty(name=f"{_META}{key}.{n // 250}", value=text[n:n + 250]))
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# ── reading a completed workbook ──────────────────────────────────────────────────────────────────────────────
def _meta_of(z: zipfile.ZipFile) -> dict:
    if "docProps/custom.xml" not in z.namelist():
        return {}
    parts: dict = {}
    try:
        for prop in ET.fromstring(z.read("docProps/custom.xml")):
            m = re.fullmatch(rf"{_META}(\w+)\.(\d+)", prop.get("name") or "")
            if m and len(prop):
                parts.setdefault(m.group(1), {})[int(m.group(2))] = prop[0].text or ""
    except ET.ParseError:
        return {}
    return {k: "".join(v[i] for i in sorted(v)) for k, v in parts.items()}


def clean_value(v: Any) -> Any:
    """The value to store: numbers stay numbers (zero included), text is trimmed, an empty cell is None."""
    if v is None:
        return None
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    if isinstance(v, (int, float)):
        return None if isinstance(v, float) and v != v else v
    if isinstance(v, datetime):
        return v.strftime("%Y-%m-%d %H:%M") if v.time() != time(0, 0) else v.strftime("%Y-%m-%d")
    if isinstance(v, (date, time)):
        return v.isoformat()
    text = str(v).replace(" ", " ").strip()
    return text or None


def read_completed(data: bytes, filename: str, t: Template) -> dict:
    """
    -> {"file", "sheet", "rows": [{"row", "tag", "standard", "values"}], "columns", "unknown_columns", "meta", "warnings"}
    Columns are matched by their exact heading, wherever they are. WorkbookError when the file cannot be used.
    """
    if not filename.lower().endswith((".xlsx", ".xlsm")):
        raise WorkbookError("Only Excel .xlsx or .xlsm files can be consolidated.")
    if len(data) > _MAX_FILE:
        raise WorkbookError("The file is larger than 20 MB.")
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
        if sum(i.file_size for i in z.infolist()) > _MAX_UNPACKED:
            raise WorkbookError("The file unpacks to an unreasonable size.")
        meta = _meta_of(z)
        wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True, keep_links=False)
    except WorkbookError:
        raise
    except Exception:
        raise WorkbookError("The file is damaged or is not an Excel workbook.")
    try:
        sheet = next((n for n in wb.sheetnames if norm(n) == SHEET), None)
        if sheet is None:
            raise WorkbookError("The workbook has no PROCESS_DB sheet.")
        ws = wb[sheet]
        ws.reset_dimensions()
        rows = ws.iter_rows(values_only=True)
        header, header_no, scanned = None, 0, 0
        for scanned, row in enumerate(rows, 1):
            if any(norm(v) == "TAG NUMBER" for v in row if v is not None):
                header, header_no = row, scanned
                break
            if scanned >= 10:
                break
        if header is None:
            raise WorkbookError("PROCESS_DB has no TAG NUMBER heading in its first 10 rows.")
        known, unknown, seen = {}, [], {}
        old_density, converted, refused = None, 0, []         # a density column still headed kg/cm3
        for i, value in enumerate(header):
            if value is None or str(value).strip() == "":
                continue
            h = t.heading(value)
            if h is None:
                unknown.append({"column": get_column_letter(i + 1), "heading": str(value).strip(), "index": i})
            elif h in seen:
                raise WorkbookError(f"The heading '{h}' appears twice (columns {get_column_letter(seen[h] + 1)} and "
                                    f"{get_column_letter(i + 1)}): the file is ambiguous.")
            else:
                seen[h], known[i] = i, h
                if norm(value) == norm(OLD_DENSITY):
                    old_density = i
        tag_head = t.standard[4]
        standard = set(t.standard)
        out, warnings, untagged = [], [], 0
        unknown_filled = {u["index"]: 0 for u in unknown}
        for offset, row in enumerate(rows, 1):
            r = header_no + offset
            if r - header_no > _MAX_ROWS:
                raise WorkbookError(f"The sheet has more than {_MAX_ROWS} data rows.")
            values = {h: clean_value(row[i]) for i, h in known.items() if i < len(row)}
            if old_density is not None and values.get(NEW_DENSITY) is not None:
                typed = values[NEW_DENSITY]
                values[NEW_DENSITY], ok = density_from_kg_cm3(typed)
                if not ok:
                    refused.append(r)
                elif values[NEW_DENSITY] != typed:
                    converted += 1
            for i in unknown_filled:
                if i < len(row) and clean_value(row[i]) is not None:
                    unknown_filled[i] += 1
            if all(v is None for v in values.values()):
                continue
            tag = values.get(tag_head)
            process = {h: v for h, v in values.items() if h not in standard and v is not None}
            if tag is None:
                if process:
                    untagged += 1
                continue
            out.append({"row": r, "tag": str(tag), "standard": {h: str(v) for h, v in values.items() if h in standard and v is not None},
                        "values": process})
        if converted:
            warnings.append(f"The density column is headed kg/cm3: {converted} value(s) were converted to kg/m3 (x 1,000,000).")
        if refused:
            warnings.append(f"{len(refused)} value(s) in the density column headed kg/cm3 are not possible kg/cm3 values and were "
                            f"not read (row {', '.join(map(str, refused[:8]))}{' …' if len(refused) > 8 else ''}): enter them under "
                            f"{NEW_DENSITY}.")
        if untagged:
            warnings.append(f"{untagged} row(s) hold process values but no TAG NUMBER: they were not read.")
        process_columns = [h for h in known.values() if h not in standard]
        if not process_columns:
            warnings.append("The file has no process data column of the master Process DB.")
    finally:
        wb.close()
    missing = _formulas_without_result(data, sheet, header_no)
    if missing:
        warnings.append(f"{missing} formula cell(s) have no saved result and were read as empty: open and save the file in Excel, "
                        "or type the values.")
    for u in unknown:
        u["filled_cells"] = unknown_filled.pop(u.pop("index"), 0)
    return {"file": filename, "sheet": sheet, "rows": out, "columns": process_columns, "unknown_columns": unknown, "meta": meta,
            "warnings": warnings}


def _formulas_without_result(data: bytes, sheet: str, header_row: int) -> int:
    try:
        formulas = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=False, keep_links=False)
        results = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True, keep_links=False)
        try:
            count = 0
            for a, b in zip(formulas[sheet].iter_rows(min_row=header_row + 1), results[sheet].iter_rows(min_row=header_row + 1)):
                count += sum(1 for x, y in zip(a, b) if x.data_type == "f" and y.value is None)
            return count
        finally:
            formulas.close()
            results.close()
    except Exception:
        return 0


def slug(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "_", text.replace("Non-Contact Radar", "NCR")).strip("_")
