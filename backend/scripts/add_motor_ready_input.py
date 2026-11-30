"""
One-off build step: a fourth digital input (ready / start permissive) on the motor typicals 3x (DOL) and 4x (VFD).

A standard MCC / VFD feeder gives local/remote, run, ready and trip feedback. The new block is a copy of the third digital input
block, placed under it; the blocks below move down. Only the twelve motor sheets, their drawings, their print areas and the INDEX
texts change. Running it twice changes nothing.
"""
from __future__ import annotations

import io
import re
import sys
import zipfile
from pathlib import Path

import openpyxl
from openpyxl.utils import column_index_from_string, get_column_letter

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from utils.loop_engine.package import _fill_data_cells                        # noqa: E402
from utils.loop_engine.registry import FIRST_DATA_ROW, _drawing_of, _sheet_parts   # noqa: E402

TEMPLATES = ROOT / "backend" / "app" / "templates" / "loop_wiring" / "LOOP_TYPICAL_TEMPLATES_FINAL_CORRECTED.xlsx"
HEIGHT = 6                       # drawing rows per signal block
DATA_COL = 32                    # the DATA BLOCK starts in column AF; the drawing is left of it
ROW_EMU = 152400                 # a 12 pt drawing row
DESCRIPTION = "READY / START PERMISSIVE FEEDBACK"
_ROW = re.compile(r'<row r="(\d+)"([^>]*?)(?:/>|>(.*?)</row>)', re.S)
_CELL = re.compile(r'<c r="([A-Z]{1,3})(\d+)"([^>]*?)(?:/>|>(.*?)</c>)', re.S)
_ANCHOR = re.compile(r"<xdr:(twoCellAnchor|oneCellAnchor)\b.*?</xdr:\1>", re.S)


def _retarget(cell: str, change) -> str:
    """Rewrite the DATA BLOCK row numbers a formula reads."""
    return re.sub(r"<f>(.*?)</f>", lambda m: "<f>" + re.sub(r"(\$?[A-Z]{2}\$)(\d+)", lambda r: r.group(1) + str(change(int(r.group(2)))),
                                                           m.group(1)) + "</f>", cell, flags=re.S)


def _move(cell: str, row: int) -> str:
    return re.sub(r'<c r="([A-Z]{1,3})\d+"', lambda m: f'<c r="{m.group(1)}{row}"', cell, count=1)


def _inline(col: int, row: int, value: str, like: str) -> str:
    style = re.search(r'\bs="(\d+)"', like)
    s = f' s="{style.group(1)}"' if style else ""
    return f'<c r="{get_column_letter(col)}{row}"{s} t="inlineStr"><is><t>{value}</t></is></c>'


def _sheet(xml: str, ws, third: int, sig_col: int, desc_col: int, tag_col: int) -> str:
    """`third`: the DATA BLOCK row of the third digital input."""
    new_data = third + 1
    start = FIRST_DATA_ROW + HEIGHT * (third - FIRST_DATA_ROW)          # first drawing row of the third DI block
    below = start + HEIGHT                                              # first drawing row that moves down
    attrs: dict[int, str] = {}
    cells: dict[tuple[int, int], str] = {}
    for m in _ROW.finditer(xml):
        r = int(m.group(1))
        attrs[r] = re.sub(r'\sspans="[^"]*"', "", m.group(2)).rstrip("/")
        for c in _CELL.finditer(m.group(3) or ""):
            cells[(r, column_index_from_string(c.group(1)))] = c.group(0)
    out: dict[tuple[int, int], str] = {}
    for (r, c), cell in cells.items():
        if c < DATA_COL:
            at = r + HEIGHT if r >= below else r
            if r >= below:
                cell = _retarget(cell, lambda n: n + 1 if n >= new_data else n)
            out[(at, c)] = _move(cell, at)
            if start <= r < below:                                      # the copy that becomes the new block
                out[(r + HEIGHT, c)] = _move(_retarget(cell, lambda n: new_data if n == third else n), r + HEIGHT)
        else:
            at = r + 1 if r >= new_data else r
            out[(at, c)] = _move(cell, at)
            if r == third:
                out[(new_data, c)] = _move(cell, new_data)
    tag = str(ws.cell(third, tag_col).value)
    out[(new_data, desc_col)] = _inline(desc_col, new_data, DESCRIPTION, out[(new_data, desc_col)])
    out[(new_data, tag_col)] = _inline(tag_col, new_data, re.sub(r"[A-Z]?$", "", tag) + "R", out[(new_data, tag_col)])
    r = FIRST_DATA_ROW                                                  # S1, S2, ... renumbered over the new row
    while re.fullmatch(r"S\d+", str(ws.cell(r if r < new_data else r - 1, sig_col).value or "")):
        out[(r, sig_col)] = _inline(sig_col, r, f"S{r - FIRST_DATA_ROW + 1}", out[(r, sig_col)])
        r += 1
    row_attrs = {r: attrs[r] for r in attrs if r < below}
    for r in sorted(attrs):
        if r >= start:
            row_attrs[r + HEIGHT] = attrs[r]
    rows = sorted(set(row_attrs) | {r for r, _ in out})
    body = "".join(f'<row r="{r}"{row_attrs.get(r, "")}>' + "".join(out[k] for k in sorted(k for k in out if k[0] == r)) + "</row>"
                   for r in rows)
    xml = re.sub(r"<sheetData>.*</sheetData>", lambda _m: f"<sheetData>{body}</sheetData>", xml, flags=re.S)
    xml = re.sub(r'(<mergeCell ref=")([A-Z]+)(\d+):([A-Z]+)(\d+)(")',
                 lambda m: (f"{m.group(1)}{m.group(2)}{int(m.group(3)) + HEIGHT * (int(m.group(3)) >= below)}:"
                            f"{m.group(4)}{int(m.group(5)) + HEIGHT * (int(m.group(5)) >= below)}{m.group(6)}")
                 if column_index_from_string(m.group(2)) < DATA_COL else m.group(0), xml)
    xml = re.sub(r'(<dimension ref="A1:[A-Z]+)(\d+)(")', lambda m: f"{m.group(1)}{int(m.group(2)) + HEIGHT}{m.group(3)}", xml)
    return xml


def _drawing(xml: str, third: int) -> str:
    start = FIRST_DATA_ROW + HEIGHT * (third - FIRST_DATA_ROW) - 1       # 0-based, as drawing anchors count
    below = start + HEIGHT
    next_id = max(int(i) for i in re.findall(r'<xdr:cNvPr id="(\d+)"', xml))

    def shifted(anchor: str) -> str:
        anchor = re.sub(r"<xdr:row>(\d+)</xdr:row>", lambda m: f"<xdr:row>{int(m.group(1)) + HEIGHT}</xdr:row>", anchor)
        return re.sub(r'(<a:off x="\d+" y=")(\d+)(")', lambda m: f"{m.group(1)}{int(m.group(2)) + HEIGHT * ROW_EMU}{m.group(3)}", anchor)

    def each(m: re.Match) -> str:
        nonlocal next_id
        anchor = m.group(0)
        row = int(re.search(r"<xdr:from>.*?<xdr:row>(\d+)</xdr:row>", anchor, re.S).group(1))
        if row >= below:
            return shifted(anchor)
        if row < start:
            return anchor
        next_id += 1
        twin = re.sub(r'<xdr:cNvPr id="\d+" name="([^"]*?)(?: \d+)?"', lambda n: f'<xdr:cNvPr id="{next_id}" name="{n.group(1)} {next_id}"', shifted(anchor))
        return anchor + twin

    return _ANCHOR.sub(each, xml)


def add_ready_input(data: bytes) -> bytes:
    z = zipfile.ZipFile(io.BytesIO(data))
    parts = _sheet_parts(z)
    wb = openpyxl.load_workbook(io.BytesIO(data))
    workbook = z.read("xl/workbook.xml").decode("utf-8")
    replace: dict[str, bytes] = {}
    for name, part in parts.items():
        if not re.match(r"[34][ABC]-[MD]_", name):
            continue
        ws = wb[name]
        columns = {str(c.value): c.column for c in ws[4] if c.value and c.column >= DATA_COL}
        inputs, r = [], FIRST_DATA_ROW
        while re.fullmatch(r"S\d+", str(ws.cell(r, columns["SIG"]).value or "")):
            if ws.cell(r, columns["IO_TYPE"]).value == "DI":
                inputs.append(r)
            r += 1
        if len(inputs) != 3:
            continue
        xml = z.read(part).decode("utf-8")
        assert 't="shared"' not in xml, name
        xml = _sheet(xml, ws, inputs[-1], columns["SIG"], columns["SIG_DESC"], columns["TAG"])
        replace[part] = xml.encode("utf-8")
        drawing = _drawing_of(z, part)
        replace[drawing] = _drawing(z.read(drawing).decode("utf-8"), inputs[-1]).encode("utf-8")
        workbook, n = re.subn(rf"(>'{re.escape(name)}'!\$A\$1:\$[A-Z]+\$)(\d+)(<)",
                              lambda m: f"{m.group(1)}{int(m.group(2)) + HEIGHT}{m.group(3)}", workbook)
        assert n == 1, name
    if not replace:
        return data
    replace["xl/workbook.xml"] = workbook.encode("utf-8")
    out = _rewrite(data, dict(replace))
    # the formulas' saved results follow the moved data, and the INDEX names the extra input
    check = openpyxl.load_workbook(io.BytesIO(out))
    z2 = zipfile.ZipFile(io.BytesIO(out))
    second: dict[str, bytes] = {}
    for name, part in parts.items():
        if part not in replace:
            continue
        values = {c.coordinate: c.value for row in check[name].iter_rows() for c in row
                  if c.value is not None and not str(c.value).startswith("=")}
        second[part] = _fill_data_cells(z2.read(part).decode("utf-8"), {}, values)[0].encode("utf-8")
    second[parts["INDEX"]] = _index(z2.read(parts["INDEX"]).decode("utf-8"), check["INDEX"]).encode("utf-8")
    return _rewrite(out, second)


def _index(xml: str, ws) -> str:
    from add_cv_ao_typicals import _set_cell, _style_of
    for row in ws.iter_rows():
        for cell in row:
            text = str(cell.value or "")
            new = re.sub(r"(DI Trip / Fault Feedback|DI Vfd Fault)", rf"\1; DI Ready / Start Permissive", text, flags=re.I)
            new = new.replace("(L/R, run, trip,", "(L/R, run, trip, ready,")
            if new != text:
                xml = _set_cell(xml, cell.coordinate, new, _style_of(xml, cell.coordinate))
    return xml


def _rewrite(data: bytes, replace: dict[str, bytes]) -> bytes:
    source = zipfile.ZipFile(io.BytesIO(data))
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for item in source.infolist():
            z.writestr(item, replace.pop(item.filename, None) or source.read(item.filename))
    return out.getvalue()


if __name__ == "__main__":
    before = TEMPLATES.read_bytes()
    after = add_ready_input(before)
    if after != before:
        TEMPLATES.write_bytes(after)
    print(TEMPLATES.name, "updated" if after != before else "already has the fourth motor input")
