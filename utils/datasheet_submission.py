"""
datasheet_submission.py - the finishing step of the Datasheet Generator's output, run once on the final workbook (after the
cover sheet is in it). Engineering values are never changed.

  * no INDEX sheet
  * cover sheet: no cell highlights, black text, black borders, no left-over revision rows of the standard cover template
  * the datasheet's header cells that pointed at the template's old cover sheet show the real values (screen header first,
    then the cover sheet's details); links to other workbooks are removed
  * Annexure-I: every column wide enough for its text, a wide REMARKS column, wrapped tag rows, one A3 page wide
  * the other sheets: no highlight colours (only the pale yellow heading bands stay), black text, text not clipped
  * cell formats are marked as applied, so LibreOffice (the PDF download) shows the same fills and borders as Excel
"""
from __future__ import annotations

import io
import re
import zipfile
from copy import copy
from typing import Optional

import openpyxl
from openpyxl.cell.cell import MergedCell
from openpyxl.styles import Alignment, Border, PatternFill, Side
from openpyxl.styles.cell_style import StyleArray
from openpyxl.utils import get_column_letter, range_boundaries
from openpyxl.worksheet.properties import PageSetupProperties
from reportlab.pdfbase.pdfmetrics import stringWidth

from .datasheet_library import _hlabel, fill_header
from .deliverable_output import COVER_SHEET_NAMES, find_cover_sheet

BLACK = "FF000000"
_A3, _A4 = 8, 9
_PT_PER_UNIT = 5.25            # one column-width unit (a digit of the 10 pt default font) in points
_CELL_PAD = 8                  # left + right space inside a cell, points
_LINE = 1.2                    # line height / font size
_COVER_REF = re.compile(r"^=\s*'?(?:\[\d+\])?\s*(?P<sheet>[^'!\[\]]+?)'?!\$?(?P<col>[A-Z]+)\$?(?P<row>\d+)(?::\$?[A-Z]+\$?\d+)?\s*$")
_PLACEHOLDER = re.compile(r"^\s*x+\s*$", re.I)
_EXTERNAL_LABELS = {"A24": "CLIENT DOC. NO.", "A25": "VA TECH DOC. NO."}   # footer labels some templates read from another file
_HEADING_FILLS = {"FFFF99", "FFFFCC"}                                      # the pale yellow of the heading bands


def _key(name: str) -> str:
    return re.sub(r"[^a-z]", "", (name or "").lower())


def _is_index(ws) -> bool:
    return _key(ws.title) == "index" or str(ws["A1"].value or "").strip().upper() == "INDEX"


def _is_annexure_1(ws) -> bool:
    name = ws.title.strip().upper()
    return "ANNEX" in name and not re.search(r"(II|\b2)\s*$", name) and bool(ws.print_title_rows)


# ── references to a cover sheet ──────────────────────────────────────────────
def _cover_ref(value) -> Optional[tuple[str, str]]:
    """('COVER SHEET', 'H7') for a formula that only reads a cell of a cover sheet (this workbook's or another's)."""
    m = _COVER_REF.match(value) if isinstance(value, str) else None
    if not m or _key(m.group("sheet")) not in COVER_SHEET_NAMES:
        return None
    return m.group("sheet"), f"{m.group('col')}{m.group('row')}"


def _header_key(ws, row: int, col: int) -> Optional[str]:
    """Which document header value a cell holds, from the label to its left or just above it."""
    for c in range(col - 1, 0, -1):
        v = ws.cell(row, c).value
        if v not in (None, "") and str(v).strip() != ":":
            if _cover_ref(v):
                break
            key = _hlabel(str(v).replace(":", " "))
            if key:
                return key
            break
    for r in (row - 1, row - 2):
        if r >= 1 and ws.cell(r, col).value not in (None, ""):
            return _hlabel(str(ws.cell(r, col).value).replace(":", " "))
    return None


def freeze_static_cover_text(wb) -> None:
    """Called by the generator while the template's own cover sheet is still there: fixed texts a sheet reads from it (the
    document title, footer labels) become plain text, so replacing or removing that cover cannot break them."""
    cover_name = find_cover_sheet(wb)
    if not cover_name:
        return
    cover = wb[cover_name]
    for ws in wb.worksheets:
        if ws.title == cover_name:
            continue
        for row in ws.iter_rows():
            for cell in row:
                ref = _cover_ref(cell.value)
                if not ref:
                    continue
                if "[" in cell.value and ref[1] in _EXTERNAL_LABELS:
                    cell.value = _EXTERNAL_LABELS[ref[1]]
                    continue
                if _header_key(ws, cell.row, cell.column):
                    continue
                text = cover[ref[1]].value
                if isinstance(text, str) and text.strip() and not text.startswith("=") and not _PLACEHOLDER.match(text):
                    cell.value = text


def _resolve_links(wb, values: dict, own_cover: Optional[str]) -> None:
    """Every formula that reads a cover sheet or another workbook becomes the value it stands for (blank when unknown)."""
    cover = wb[own_cover] if own_cover else None
    for ws in wb.worksheets:
        if _key(ws.title) in COVER_SHEET_NAMES:
            for row in ws.iter_rows():
                for cell in row:
                    if isinstance(cell.value, str) and cell.value.startswith("=") and "[" in cell.value:
                        cell.value = None
            continue
        for row in ws.iter_rows():
            for cell in row:
                v = cell.value
                if not (isinstance(v, str) and v.startswith("=")):
                    continue
                ref = _cover_ref(v)
                if ref:
                    if "[" in v and ref[1] in _EXTERNAL_LABELS:
                        cell.value = _EXTERNAL_LABELS[ref[1]]
                        continue
                    key = _header_key(ws, cell.row, cell.column)
                    new = str(values.get(key) or "").strip() if key else ""
                    if not new and cover is not None:                       # the template's own cover is still in the document
                        target = cover[ref[1]].value
                        if target is not None and not str(target).startswith("="):
                            new = target
                    cell.value = new if new != "" else None
                    continue
                sheets = [a or b for a, b in re.findall(r"'([^']+)'!|\b([A-Za-z_][\w.]*)!", v)]
                if "[" in v or any(s not in wb.sheetnames for s in sheets):
                    cell.value = None


def _drop_broken_names(wb) -> None:
    for holder in [wb] + list(wb.worksheets):
        names = getattr(holder, "defined_names", None)
        if not names:
            continue
        for name in list(names.keys()):
            text = str(names[name].attr_text or "")
            sheets = [a or b for a, b in re.findall(r"'([^']+)'!|\b([A-Za-z_][\w.]*)!", text)]
            if "[" in text or "#REF" in text or any(s not in wb.sheetnames for s in sheets):
                del names[name]


# ── cover sheet ──────────────────────────────────────────────────────────────
def _style_cover(ws, cover: Optional[dict]) -> None:
    if cover and cover.get("standard"):
        from .coversheet_generator import _REVISION_ROWS
        for r in _REVISION_ROWS[int(cover.get("revision_count") or 0):]:   # the template carries a sample revision row
            for col in "ABCILO":
                cell = ws[f"{col}{r}"]
                if not isinstance(cell, MergedCell):
                    cell.value = None
    for row in ws.iter_rows():
        for cell in row:
            if not cell.has_style:
                continue
            if cell.fill is not None and cell.fill.fill_type:
                cell.fill = PatternFill(fill_type=None)
            font = copy(cell.font)
            font.color = BLACK
            cell.font = font
            border = cell.border
            sides = {}
            for n in ("left", "right", "top", "bottom"):
                s = getattr(border, n)
                sides[n] = Side(style=s.style, color=BLACK) if s is not None and s.style else Side()
            cell.border = Border(**sides)
    ws.conditional_formatting = type(ws.conditional_formatting)()
    _fit_one_page(ws)


# ── shared sheet helpers ─────────────────────────────────────────────────────
def _fit_one_page(ws) -> None:
    if ws.sheet_properties.pageSetUpPr is None:
        ws.sheet_properties.pageSetUpPr = PageSetupProperties()
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = 1, 1
    ws.print_options.horizontalCentered = True


def _rgb(wb, color) -> Optional[str]:
    if color is None:
        return None
    if color.type == "rgb":
        return str(color.rgb)[-6:]
    if color.type == "indexed":
        palette = wb._colors
        return str(palette[color.indexed])[-6:] if color.indexed < len(palette) else None
    return None


def _plain_colours(wb, ws) -> None:
    """An issued document has no highlighted cells and no coloured text: the templates mark cells to be typed in, checked
    or removed with fills and red text. Only the pale yellow heading bands stay."""
    for row in ws.iter_rows():
        for cell in row:
            if not cell.has_style:
                continue
            if cell.fill is not None and cell.fill.fill_type and _rgb(wb, cell.fill.fgColor) not in _HEADING_FILLS:
                cell.fill = PatternFill(fill_type=None)
            if cell.font is not None and cell.font.color is not None:
                font = copy(cell.font)
                font.color = BLACK
                cell.font = font


def _column_map(ws, last: int) -> dict[int, tuple[float, bool]]:
    """column -> (width, hidden), with the template's grouped column ranges spelled out."""
    default = ws.sheet_format.defaultColWidth or 9.14
    out = {c: (default, False) for c in range(1, last + 1)}
    for letter, dim in ws.column_dimensions.items():
        lo = dim.min or openpyxl.utils.column_index_from_string(letter)
        hi = dim.max or lo
        for c in range(lo, min(hi, last) + 1):
            out[c] = (dim.width or default, bool(dim.hidden))
    return out


def _merges(ws) -> dict[tuple[int, int], object]:
    out = {}
    for m in ws.merged_cells.ranges:
        for r in range(m.min_row, m.max_row + 1):
            for c in range(m.min_col, m.max_col + 1):
                out[(r, c)] = m
    return out


def _font(cell) -> tuple[str, float]:
    f = cell.font
    return ("Helvetica-Bold" if f is not None and f.b else "Helvetica"), float((f.sz if f is not None else None) or 10)


def _measure(text: str, font: str, size: float) -> float:
    return stringWidth(text.encode("cp1252", "replace").decode("cp1252"), font, size) * 1.06


def _lines(text: str, font: str, size: float, room: float) -> int:
    """How many lines the text takes when wrapped at spaces into `room` points."""
    room = max(room, 1.0)
    total = 0
    for part in str(text).split("\n"):
        line, n = "", 1
        for word in part.split():
            trial = f"{line} {word}".strip()
            if _measure(trial, font, size) <= room:
                line = trial
                continue
            if line:
                n += 1
            w = _measure(word, font, size)
            n += int(w // room) if w > room else 0
            line = word
        total += n
    return total


def _text_of(cell) -> str:
    v = cell.value
    return "" if v is None or (isinstance(v, str) and v.startswith("=")) else str(v)


# ── Annexure-I ───────────────────────────────────────────────────────────────
_DATA_CHARS, _REMARK_CHARS = 13, 36        # the width at which an ordinary / a remarks cell starts to wrap


def _widen_title_values(ws, head_top: int, last: int) -> None:
    """A document number or date above the table gets the empty cells to its right, not just one narrow column."""
    merged = _merges(ws)
    for r in range(1, head_top):
        for c in range(4, last + 1):
            if (r, c) in merged or not _text_of(ws.cell(r, c)) or not _header_key(ws, r, c):
                continue
            end = c
            while end < last and (r, end + 1) not in merged and ws.cell(r, end + 1).value in (None, ""):
                end += 1
            if end > c:
                right = copy(ws.cell(r, end).border.right)
                ws.merge_cells(start_row=r, start_column=c, end_row=r, end_column=end)
                edge = ws.cell(r, end)
                border = copy(edge.border)
                border.right = right
                edge.border = border


def _same_row_style(ws, first: int, last_row: int, last: int) -> None:
    """Rows added below the template's own rows sometimes carry no format: they take the first tag row's."""
    def bordered(r: int) -> int:
        return sum(1 for c in range(1, last + 1) if ws.cell(r, c).has_style and ws.cell(r, c).border.bottom is not None
                   and ws.cell(r, c).border.bottom.style)

    wanted = bordered(first)
    for r in range(first + 1, last_row + 1):
        if bordered(r) < wanted:
            for c in range(1, last + 1):
                source, target = ws.cell(first, c), ws.cell(r, c)
                if not isinstance(source, MergedCell) and not isinstance(target, MergedCell):
                    target._style = copy(source._style)


def _fit_annexure(ws) -> None:
    rows = [int(x) for x in re.findall(r"\d+", str(ws.print_title_rows))]
    head_top, data_start = rows[0], rows[-1] + 1
    area = str(ws.print_area or "").split("!")[-1].split(",")[0].replace("$", "")
    if area:
        last = range_boundaries(area)[2]
    else:
        last = max(c.column for row in ws.iter_rows(min_row=head_top, max_row=data_start) for c in row if c.value not in (None, ""))
    cols = _column_map(ws, last)
    _widen_title_values(ws, head_top, last)
    merged = _merges(ws)
    last_row = max([c.row for row in ws.iter_rows(max_col=last) for c in row if c.value not in (None, "")] or [data_start])
    _same_row_style(ws, data_start, last_row, last)
    remarks = {c for c in range(1, last + 1)
               if any("REMARK" in _text_of(ws.cell(r, c)).upper() for r in range(head_top, data_start))}

    need = {c: 0.0 for c in range(1, last + 1)}             # points
    spans: list[tuple[int, int, float]] = []                 # (first column, last column, points) of headings across columns
    full = {c: 0.0 for c in need}
    data_size = {c: 10.0 for c in need}
    for r in range(1, last_row + 1):
        for c in range(1, last + 1):
            cell = ws.cell(r, c)
            m = merged.get((r, c))
            if isinstance(cell, MergedCell) or not _text_of(cell):
                if r >= data_start and not isinstance(cell, MergedCell):
                    data_size[c] = max(data_size[c], _font(cell)[1])
                continue
            font, size = _font(cell)
            text = _text_of(cell)
            word = max((_measure(w, font, size) for w in text.split()), default=0.0)
            lo, hi = (m.min_col, min(m.max_col, last)) if m else (c, c)
            if r < data_start:
                if r < head_top and (not m or (c > 3 and _header_key(ws, r, c))):   # title block: on one line
                    word = max(_measure(p, font, size) for p in text.split("\n"))
                elif r < head_top and m and m.min_col == 1 and m.max_col >= last:
                    continue
                if lo == hi:
                    need[c] = max(need[c], word)
                else:
                    spans.append((lo, hi, word))
            else:
                data_size[c] = max(data_size[c], size)
                if lo == hi:
                    need[c] = max(need[c], word)
                    full[c] = max(full[c], max(_measure(p, font, size) for p in text.split("\n")))
    width = {}
    for c in range(1, last + 1):
        old, hidden = cols[c]
        if hidden or old < 1:
            width[c] = (old, True)
            continue
        char = 0.58 * data_size[c]
        pts = max(need[c], min(full[c], _DATA_CHARS * char), 3 * char)
        if c in remarks:
            pts = max(need[c], min(full[c], _REMARK_CHARS * char), old * _PT_PER_UNIT * 1.8, 24 * char)
        width[c] = (round((pts + _CELL_PAD) / _PT_PER_UNIT, 2), False)
    for lo, hi, pts in spans:
        shown = [c for c in range(lo, hi + 1) if not width[c][1]]
        short = (pts + _CELL_PAD) / _PT_PER_UNIT - sum(width[c][0] for c in shown)
        if shown and short > 0:
            for c in shown:
                width[c] = (round(width[c][0] + short / len(shown), 2), False)

    for letter in list(ws.column_dimensions.keys()):
        del ws.column_dimensions[letter]
    for c, (w, hidden) in width.items():
        dim = ws.column_dimensions[get_column_letter(c)]
        dim.width, dim.hidden = w, hidden
    for row in ws.iter_rows(min_col=last + 1):             # nothing outside the table
        for cell in row:
            if cell.has_style and cell.value in (None, "") and (cell.row, cell.column) not in merged:
                cell._style = StyleArray()

    heights: dict[int, float] = {}
    for r in range(1, last_row + 1):
        for c in range(1, last + 1):
            cell = ws.cell(r, c)
            m = merged.get((r, c))
            if r < head_top and cell.has_style and _text_of(cell) and not cell.alignment.horizontal in ("center", "right"):
                al = copy(cell.alignment)
                al.horizontal, al.indent = "left", 1                   # the title block: text clear of the border
                cell.alignment = al
            if r >= head_top and cell.has_style:
                al = copy(cell.alignment)
                al.wrap_text, al.shrink_to_fit = True, False
                if r >= data_start:
                    al.vertical = "center"
                cell.alignment = al
            if isinstance(cell, MergedCell) or not _text_of(cell) or width[c][1] or (r < head_top and not m):
                continue
            font, size = _font(cell)
            lo, hi = (m.min_col, min(m.max_col, last)) if m else (c, c)
            room = sum(width[k][0] for k in range(lo, hi + 1) if not width[k][1]) * _PT_PER_UNIT - _CELL_PAD * 0.5
            pts = _lines(_text_of(cell), font, size, room) * size * _LINE + 6
            top, bottom = (m.min_row, m.max_row) if m else (r, r)
            if r >= data_start:
                heights[r] = max(heights.get(r, 0.0), pts, 2 * size * _LINE + 8)
            else:
                have = sum(heights.get(k, ws.row_dimensions[k].height or 15) for k in range(top, bottom + 1))
                if pts > have:
                    heights[bottom] = heights.get(bottom, ws.row_dimensions[bottom].height or 15) + pts - have
    for r, h in heights.items():
        ws.row_dimensions[r].height = round(min(h, 409), 2)

    ws.print_area = f"A1:{get_column_letter(last)}{last_row}"
    if ws.sheet_properties.pageSetUpPr is None:
        ws.sheet_properties.pageSetUpPr = PageSetupProperties()
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    if last > 12 or not ws.page_setup.paperSize:
        ws.page_setup.paperSize = _A3 if last > 12 else _A4
    ws.page_setup.orientation = "landscape"
    ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = 1, 0
    ws.print_options.horizontalCentered = True


# ── datasheet and spare sheets ───────────────────────────────────────────────
def _join_label_cells(ws) -> None:
    """A label in column B that is longer than its column runs across the empty cells C-E (and their stray borders):
    merge B:E, the label area of the datasheet layout."""
    merged = _merges(ws)
    width = _column_map(ws, 6)
    for r in range(1, ws.max_row + 1):
        label, value = ws.cell(r, 2), ws.cell(r, 6)
        if not _text_of(label) or value.value in (None, "") or any((r, c) in merged for c in range(2, 6)):
            continue
        if any(ws.cell(r, c).value not in (None, "") for c in range(3, 6)):
            continue
        font, size = _font(label)
        if _measure(_text_of(label), font, size) <= width[2][0] * _PT_PER_UNIT:
            continue
        right = copy(ws.cell(r, 5).border.right)
        ws.merge_cells(start_row=r, start_column=2, end_row=r, end_column=5)
        edge = ws.cell(r, 5)
        border = copy(edge.border)
        border.right = right
        edge.border = border


def _unclip(ws) -> None:
    """Text that does not fit its cell (a merged block, or a cell with a filled neighbour) wraps, and the row grows."""
    merged = _merges(ws)
    cols = _column_map(ws, min(ws.max_column, 60))
    heights: dict[int, float] = {}
    for row in ws.iter_rows(max_col=min(ws.max_column, 60)):
        for cell in row:
            r, c = cell.row, cell.column
            if isinstance(cell, MergedCell) or not _text_of(cell) or cols[c][1]:
                continue
            m = merged.get((r, c))
            if m and m.max_row != m.min_row:
                continue
            lo, hi = (m.min_col, min(m.max_col, len(cols))) if m else (c, c)
            room = sum(cols[k][0] for k in range(lo, hi + 1) if not cols[k][1]) * _PT_PER_UNIT - 3
            font, size = _font(cell)
            text = _text_of(cell)
            long = any(_measure(p, font, size) / 1.06 > room for p in text.split("\n")) or "\n" in text
            neighbour = c < len(cols) and ws.cell(r, hi + 1).value not in (None, "")
            if not long or not (m or neighbour or cell.alignment.wrap_text):
                continue
            al = copy(cell.alignment)
            al.wrap_text = True
            cell.alignment = al
            pts = _lines(text, font, size, room) * size * _LINE + 3
            if pts > (ws.row_dimensions[r].height or 15):
                heights[r] = max(heights.get(r, 0.0), pts)
    for r, h in heights.items():
        ws.row_dimensions[r].height = round(min(h, 409), 2)


# ── the whole document ───────────────────────────────────────────────────────
def mark_formats_applied(data: bytes) -> bytes:
    """openpyxl leaves out the apply* flags of cell formats, and the templates' cell formats hang on named styles that
    carry shading. Excel shows the cell's own format; LibreOffice takes fill and border from the named style (grey pages,
    missing borders in the PDF). Every cell format is flagged as applied and based on the plain Normal style."""
    def flag(m: re.Match) -> str:
        attrs = re.sub(r'\bxfId="\d+"', 'xfId="0"', m.group(1))
        for name in ("applyNumberFormat", "applyFont", "applyFill", "applyBorder"):
            if f"{name}=" not in attrs:
                attrs += f' {name}="1"'
        return f"<xf{attrs}{m.group(2)}"

    src = zipfile.ZipFile(io.BytesIO(data))
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as out:
        for item in src.infolist():
            part = src.read(item.filename)
            if item.filename == "xl/styles.xml":
                xml = part.decode("utf-8")
                xml = re.sub(r"(<cellXfs\b.*?</cellXfs>)",
                             lambda block: re.sub(r"<xf\b([^>]*?)\s*(/?>)", flag, block.group(1)), xml, count=1, flags=re.S)
                part = xml.encode("utf-8")
            out.writestr(item, part)
    return buf.getvalue()


def finish(data: bytes, header: Optional[dict] = None, cover: Optional[dict] = None) -> bytes:
    """`header`: values typed on the Datasheet screen. `cover`: None when the document keeps the template's own cover
    sheet (or has none), else {"values": {...}, "revision_count": n, "standard": bool} of the cover sheet put in."""
    wb = openpyxl.load_workbook(io.BytesIO(data), keep_links=False)
    for ws in list(wb.worksheets):
        if _is_index(ws) and len(wb.worksheets) > 1:
            del wb[ws.title]
    values = {k: v for k, v in ((cover or {}).get("values") or {}).items() if str(v or "").strip()}
    values.update({k: v for k, v in (header or {}).items() if str(v or "").strip()})
    cover_name = find_cover_sheet(wb)
    _resolve_links(wb, values, cover_name if cover is None else None)
    _drop_broken_names(wb)
    for ws in wb.worksheets:
        if ws.title == cover_name:
            _style_cover(ws, cover)
            continue
        _plain_colours(wb, ws)
        if _is_annexure_1(ws):
            fill_header(ws, values)
            _fit_annexure(ws)
        else:
            fill_header(ws, values)
            _join_label_cells(ws)
            _unclip(ws)
            if not ws.row_breaks.brk:
                _fit_one_page(ws)
                if ws.max_row > 90:                             # a long datasheet: one page wide, as many pages as needed
                    ws.page_setup.fitToHeight = 0
    wb.active = 0
    for ws in wb.worksheets:
        ws.sheet_view.tabSelected = ws is wb.worksheets[0]
    buf = io.BytesIO()
    wb.save(buf)
    from .workbook_assembly import restore_template_fidelity
    out = restore_template_fidelity(buf.getvalue(), data, wb.sheetnames)
    return mark_formats_applied(out)


def finish_package(data: bytes, filename: str, header: Optional[dict] = None, cover: Optional[dict] = None) -> bytes:
    """`finish` for one workbook, or for every workbook of the .zip of individual datasheets."""
    if not filename.lower().endswith(".zip"):
        return finish(data, header, cover)
    src = zipfile.ZipFile(io.BytesIO(data))
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as out:
        for item in src.infolist():
            part = src.read(item.filename)
            if item.filename.lower().endswith(".xlsx"):
                part = finish(part, header, cover)
            out.writestr(item, part)
    return buf.getvalue()
