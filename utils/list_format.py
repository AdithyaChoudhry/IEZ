"""
list_format.py - presentation of the generated data worksheet of the Instrument List and I/O List generators (and of nothing else).

    format_list_sheet(ws, rows, cols)   column widths and row heights from the contents, every cell centred both ways, thin grid on the data,
                                        thick borders and a one-point-larger bold font on the heading row, A3 landscape print setup
                                        with the heading row repeated on every page.  -> {"columns", "rows", "scale", "font_pt"}
    scale_note(figures)                 a sentence for the user when the selected columns print very small, else ""

No cell value is read back changed: only styles, sizes and print settings are written.

Text is measured with the character widths of Calibri (the list font; Carlito, which LibreOffice substitutes for it, has the same widths),
because openpyxl cannot auto-fit and Excel does not auto-fit the height of rows written by a program.
"""
from __future__ import annotations

import re
from copy import copy
from functools import lru_cache

from openpyxl.styles import Alignment, Border, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.page import PageMargins

from utils.fast_style import apply as apply_style

# advance widths of characters 32..126, in 1/1000 em
_REGULAR = [int(v) for v in (
    "226,326,401,498,507,715,682,221,303,303,498,498,250,306,252,386,507,507,507,507,507,507,507,507,507,507,268,268,498,498,498,463,894,"
    "579,544,533,615,488,459,631,623,252,319,520,420,855,646,662,517,673,543,459,487,642,567,890,519,487,468,307,386,307,498,498,291,"
    "479,525,423,525,498,305,471,525,230,239,455,230,799,525,527,525,525,349,391,335,525,452,715,433,453,395,314,460,314,498").split(",")]
_BOLD = [int(v) for v in (
    "226,326,438,498,507,729,705,233,312,312,498,498,258,306,267,430,507,507,507,507,507,507,507,507,507,507,276,276,498,498,498,463,898,"
    "606,561,529,630,488,459,637,631,267,331,547,423,874,659,676,532,686,563,473,495,653,591,906,551,520,478,325,430,325,498,498,300,"
    "494,537,418,537,503,316,474,537,246,255,480,246,813,537,538,537,537,355,399,347,537,473,745,459,474,397,344,475,344,498").split(",")]

_PT_PER_UNIT = 5.25               # one unit of Excel column width, in points (default workbook font)
_PAD = 6.0                        # space between the text and the two cell borders, in points
_FILL = 0.98                      # share of the free width a line may use before it is counted as wrapped
_COMPACT = (8.5, 28.0)            # minimum / maximum column width (Excel units) of codes, numbers and classification columns
_TEXT = (15.0, 52.0)              # ... of descriptive columns
_MAX_WORD = 34.0                  # an unbroken code (tag, line number) may widen a column up to this
# columns that are given a guaranteed width of their own (minimum, maximum): the minimum is not reduced to fit the page
_WIDE = ((re.compile(r"EQUIPMENT DESCRIPTION"), 45.0, 65.0),
         (re.compile(r"SIGNAL DESCRIPTION"), 32.0, 52.0),
         (re.compile(r"SERVICE"), 28.0, 52.0),
         (re.compile(r"INSTRUMENT TYPE"), 31.0, 45.0),
         (re.compile(r"REMARK"), 26.0, 45.0))
_MARGINS = PageMargins(left=0.25, right=0.25, top=0.4, bottom=0.4, header=0.2, footer=0.2)
_PRINTABLE_PT = 1190.5 - 2 * 18.0                 # A3 landscape width inside the side margins
_COMFORT_SCALE = 0.82             # widths are balanced to print at about this scale when the columns allow it
_HEAD_AIR = 3.0                    # thick heading borders take some of the cell
_IDENTIFIER = re.compile(r"\bTAG\b|LOOP (NO|NUMBER)|P ?& ?ID")     # these are never broken over two lines
_SMALL_PT = 7.0                   # below this printed size the user is told

_THIN = Side(style="thin", color="000000")
_THICK = Side(style="thick", color="000000")
_GRID = Border(left=_THIN, right=_THIN, top=_THIN, bottom=_THIN)
_HEAD_BORDER = Border(left=_THICK, right=_THICK, top=_THICK, bottom=_THICK)

# how wide a column may grow is decided by its heading first, then by what it holds (every cell is centred)
_TEXT_HEADS = re.compile(r"DESCRIPTION|REMARK|COMMENT|NOTE|DETAIL|SERVICE|(INSTRUMENT|EQUIPMENT) (TYPE|NAME)|MEASURING TYPE")
_COMPACT_HEADS = re.compile(r"^S[. ]*NO|^SL|^SI[. ]|\bTAG\b|LOOP|P ?& ?ID|\bNO\b|NO\.|NUMBER|\bREV\b|SIGNAL I/?O|I/O TYPE|CLASSIFICATION|"
                           r"\bAREA\b|LOCATION|SCOPE|SYSTEM|HART|SUPPLY|RANGE|UNIT|UOM|SET ?POINT|SIZE|QTY|MOC|\bLINE\b|WIRE|IS/NIS|LOAD|"
                           r"STATUS|PACKAGE|CODE|CABLE|GLAND|JUNCTION")


def _clean(value) -> str:
    return "" if value is None else str(value)


@lru_cache(maxsize=131072)
def _width(text: str, size: float, bold: bool) -> float:
    table = _BOLD if bold else _REGULAR
    return sum(table[ord(ch) - 32] if 32 <= ord(ch) < 127 else 560 for ch in text) * size / 1000.0


def _words(text: str) -> list[str]:
    """Pieces a line may break between: spaces, and after a hyphen or slash (as Excel and LibreOffice wrap)."""
    return re.findall(r"[^\s\-/]+[\-/]*|[\-/]+|\s+", text)


@lru_cache(maxsize=131072)
def _lines(text: str, avail: float, size: float, bold: bool) -> int:
    total = 0
    for part in text.split("\n"):
        lines, used = 1, 0.0
        for word in _words(part):
            w = _width(word, size, bold)
            if word.isspace():
                used += w
                continue
            if used + w <= avail:
                used += w
                continue
            if used > 0:
                lines += 1
                used = 0.0
            while w > avail:                      # a word longer than the cell is broken
                lines += 1
                w -= avail
            used = w
        total += lines
    return total


def _head(heading: str) -> str:
    return re.sub(r"\s+", " ", heading or "").strip().upper()


def column_kind(heading: str, values: list[str]) -> str:
    """'text' for descriptive columns, 'compact' for identifiers, classifications and numbers."""
    head = _head(heading)
    if _TEXT_HEADS.search(head):
        return "text"
    if _COMPACT_HEADS.search(head):
        return "compact"
    filled = [v.strip() for v in values if v.strip() and v.strip() != "-"]
    if not filled:
        return "compact"
    numeric = sum(1 for v in filled if re.fullmatch(r"[-+<>]?[\d.,\s]+(\s*(-|to)\s*[-+]?[\d.,]+)?\s*%?", v))
    if numeric >= 0.8 * len(filled):
        return "compact"
    lengths = sorted(len(v) for v in filled)
    wordy = sum(1 for v in filled if len(v.split()) >= 3)
    return "text" if lengths[int(0.9 * (len(lengths) - 1))] > 24 or wordy >= 0.5 * len(filled) else "compact"


def _percentile(ordered: list[float], q: float) -> float:
    return ordered[int(q * (len(ordered) - 1))] if ordered else 0.0


def column_widths(headings: list[str], columns: list[list[str]], kinds: list[str], size: float) -> list[float]:
    """
    Excel column widths. For every column: wide enough for the longest heading word and for (nearly) every unbroken word of the data;
    wanted width = what 90 % of its values need on one line, so that one unusually long value wraps instead of widening the column.
    Compact and descriptive columns have their own minimum and maximum; a column with no data is only as wide as its heading needs.
    Equipment / signal description, service, instrument type and remarks (_WIDE) have larger ones. When the wanted widths are too wide for a
    readable A3 page the extra above each column's minimum is reduced in proportion, and the text wraps.
    """
    least, wanted = [], []
    for head, values, kind in zip(headings, columns, kinds):
        lo, hi = _TEXT if kind == "text" else _COMPACT
        wide = next(((a, b) for rx, a, b in _WIDE if rx.search(_head(head))), None)
        if wide:
            lo, hi = wide
        distinct = set(values)
        sizes = {v: _width(v, size, False) for v in distinct}
        longest = {v: max((_width(w, size, False) for w in v.split()), default=0.0) for v in distinct}
        head_word = max((_width(w, size + 1, True) for w in _words(head) if not w.isspace()), default=0.0)
        identifier = bool(_IDENTIFIER.search(_head(head)))
        word = _percentile(sorted(longest[v] for v in values if v), 1.0 if identifier else 0.98)
        english = {w for v in distinct for w in re.split(r"[\s\-/(),.]+", v) if w.isalpha() and 8 <= len(w) <= 18}
        word = max([word] + [_width(w, size, False) for w in english])          # an ordinary word is never split in two
        full = _percentile(sorted(sizes[v] for v in values if v), 0.90)
        units = lambda pt: (pt / _FILL + _PAD) / _PT_PER_UNIT
        floor = max(_COMPACT[0], units(head_word + _HEAD_AIR), min(_MAX_WORD, units(word)))
        if (kind == "text" or wide) and any(v.strip() for v in distinct):
            floor = max(floor, lo)
        want = max(floor, min(hi, units(full)))
        least.append(floor)
        wanted.append(want)
    budget = max(_PRINTABLE_PT / _COMFORT_SCALE / _PT_PER_UNIT, sum(least) * 1.02)
    extra = sum(w - m for w, m in zip(wanted, least))
    share = min(1.0, max(0.0, budget - sum(least)) / extra) if extra else 0.0
    return [round(m + (w - m) * share, 1) for w, m in zip(wanted, least)]


def format_list_sheet(ws, rows: int | None = None, cols: int | None = None, header_row: int = 1) -> dict:
    """Format the table whose headings are in `header_row` and whose data runs to row `rows`, columns 1..`cols`."""
    from utils.io_list_print import page_setup

    rows, cols = rows or ws.max_row, cols or ws.max_column
    heads = [_clean(ws.cell(header_row, c).value) for c in range(1, cols + 1)]
    data = [[_clean(ws.cell(r, c).value) for r in range(header_row + 1, rows + 1)] for c in range(1, cols + 1)]
    sample = ws.cell(min(header_row + 1, rows), 1).font
    size = float(sample.sz or 11)

    kinds = [column_kind(h, v) for h, v in zip(heads, data)]
    widths = column_widths(heads, data, kinds, size)
    for c, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(c)].width = w
    avail = [max(8.0, w * _PT_PER_UNIT - _PAD) for w in widths]

    head_font = copy(sample)
    head_font.sz, head_font.b = size + 1, True
    body_font = copy(sample)
    body_font.b = False
    centre = Alignment(horizontal="center", vertical="center", wrap_text=True)

    # heading row: two points of extra air above and below
    n = max(_lines(h, (a - _HEAD_AIR) * _FILL, size + 1, True) for h, a in zip(heads, avail))
    ws.row_dimensions[header_row].height = min(409.0, round(n * (size + 1) * 1.28 + 12, 1))
    for c in range(1, cols + 1):
        apply_style(ws.cell(header_row, c), font=head_font, alignment=centre, border=_HEAD_BORDER)
    line, least = size * 1.31, size * 1.31 + 6
    for i, r in enumerate(range(header_row + 1, rows + 1)):
        n = max(_lines(data[c][i], avail[c] * _FILL, size, False) for c in range(cols))
        ws.row_dimensions[r].height = min(409.0, round(max(least, n * line + 6), 1))
        for c in range(1, cols + 1):
            apply_style(ws.cell(r, c), font=body_font, alignment=centre, border=_GRID)

    page_setup(ws, "A3", "landscape", 0, area=f"A1:{get_column_letter(cols)}{rows}", titles=f"{header_row}:{header_row}",
               margins=copy(_MARGINS))
    ws.page_setup.pageOrder = "downThenOver"
    ws.print_options.horizontalCentered = True
    ws.print_options.verticalCentered = False
    ws.print_options.gridLines = False
    ws.print_options.headings = False

    scale = min(1.0, _PRINTABLE_PT / (sum(widths) * _PT_PER_UNIT))
    return {"columns": cols, "rows": rows, "scale": round(scale, 2), "font_pt": round(size * scale, 1)}


def scale_note(figures: dict) -> str:
    if not figures or figures.get("font_pt", 99) >= _SMALL_PT:
        return ""
    return (f"{figures['columns']} columns on one A3 page width print at about {figures['font_pt']} pt: "
            "select fewer columns for larger text.")
