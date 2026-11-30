"""
One-off build step: add loop type 8, CV-AO (control valve command, analog output), to the two Loop Wiring masters.

    LOOP_TYPICAL_TEMPLATES_FINAL_CORRECTED.xlsx   six typicals 8A/8B/8C - M/D, cloned from the AI 2-wire typicals (same junction box,
                                                  cables, marshalling and SPD wiring; titles, notes and example row for a valve command)
    STANDARD_IO_ASSIGNMENT_TEMPLATE_Final.xlsx    CV-AO in LOOKUPS, the LOOP_TYPE drop-down, TYPICAL_MATRIX and the typical list

Both workbooks are edited at package level: the existing sheets and drawings keep their bytes. Running it twice changes nothing.
"""
from __future__ import annotations

import io
import re
import sys
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

import openpyxl

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from utils.loop_engine.package import _cell_xml, _fill_data_cells            # noqa: E402
from utils.loop_engine.registry import _drawing_of, _sheet_parts             # noqa: E402

DIR = ROOT / "backend" / "app" / "templates" / "loop_wiring"
TEMPLATES = DIR / "LOOP_TYPICAL_TEMPLATES_FINAL_CORRECTED.xlsx"
MASTER = DIR / "STANDARD_IO_ASSIGNMENT_TEMPLATE_Final.xlsx"
CODE, NUMBER = "CV-AO", 8
TITLE = "CONTROL VALVE COMMAND (AO 4-20 mA)"
DESCRIPTION = "Control valve command (analog output to the positioner)"
NOTE_1 = "1. 4-20 mA command from the AO channel to the control valve positioner."
VARIANTS = [(spd, term) for term in ("M", "D") for spd in ("A", "B", "C")]
AI_TITLE = "AI 2-WIRE TRANSMITTER (LOOP POWERED)"


def _rewrite(data: bytes, replace: dict[str, bytes]) -> bytes:
    source = zipfile.ZipFile(io.BytesIO(data))
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for item in source.infolist():
            z.writestr(item, replace.pop(item.filename, None) or source.read(item.filename))
        for name, part in replace.items():
            z.writestr(name, part)
    return out.getvalue()


def _text_cell(xml: str, row: int, edits: dict[str, str], values: dict) -> str:
    return _fill_data_cells(xml, {row: edits}, values)[0]


# ── the drawing templates ────────────────────────────────────────────────────
def add_templates(data: bytes) -> bytes:
    z = zipfile.ZipFile(io.BytesIO(data))
    parts = _sheet_parts(z)
    if any(f"_{CODE}_" in name for name in parts):
        return data
    wb = openpyxl.load_workbook(io.BytesIO(data))
    workbook = z.read("xl/workbook.xml").decode("utf-8")
    rels = z.read("xl/_rels/workbook.xml.rels").decode("utf-8")
    types = z.read("[Content_Types].xml").decode("utf-8")
    sheet_no = max(int(m) for m in re.findall(r"xl/worksheets/sheet(\d+)\.xml", " ".join(z.namelist())))
    drawing_no = max(int(m) for m in re.findall(r"xl/drawings/drawing(\d+)\.xml", " ".join(z.namelist())))
    sheet_id = max(int(m) for m in re.findall(r'sheetId="(\d+)"', workbook))
    position = len(parts)
    replace: dict[str, bytes] = {}
    for i, (spd, term) in enumerate(VARIANTS):
        source = next(n for n in parts if n.startswith(f"1{spd}-{term}_AI-2W_"))
        old, new = f"1{spd}-{term}", f"{NUMBER}{spd}-{term}"
        name = source.replace(old, new).replace("AI-2W", CODE)
        ws = wb[source]
        values = {c.coordinate: c.value for row in ws.iter_rows() for c in row
                  if c.value is not None and not str(c.value).startswith("=")}
        edits = {
            "L1": values["L1"].replace(old, new).replace(AI_TITLE, TITLE),
            "A3": "FIELD DEVICE  (VALVE POSITIONER)",
            "A48": NOTE_1 + "\n" + values["A48"].split("\n", 1)[1],
            "O47": values["O47"].replace(old, new), "AD48": new, "O50": f"Loop type : {TITLE}",
            "AG2": "XXXX-F-0001", "AI2": "FLOW CONTROL", "AK2": f"XXXX-INC-TYP-LOOP-{NUMBER:03d}",
            "AG5": "XXXX-FCV-0001", "AH5": "CONTROL VALVE POSITION COMMAND 4-20 mA", "AI5": "AO",
            "BI5": "AO101", "BJ5": "AO 08",
        }
        assert TITLE in edits["L1"] and new in edits["O47"], (source, edits["L1"], edits["O47"])
        values.update(edits)
        by_row: dict[int, dict[str, str]] = {}
        for ref, value in edits.items():
            m = re.match(r"([A-Z]+)(\d+)", ref)
            by_row.setdefault(int(m.group(2)), {})[m.group(1)] = value
        xml = _fill_data_cells(z.read(parts[source]).decode("utf-8"), by_row, values)[0]
        xml = xml.replace(' tabSelected="1"', "").replace(source, name)
        xml = re.sub(r'(<c r="A48"[^>]*t="inlineStr"><is>)<t>', r'\1<t xml:space="preserve">', xml)

        sheet_no, drawing_no, sheet_id = sheet_no + 1, drawing_no + 1, sheet_id + 1
        part, drawing = f"xl/worksheets/sheet{sheet_no}.xml", f"xl/drawings/drawing{drawing_no}.xml"
        replace[part] = xml.encode("utf-8")
        old_drawing = _drawing_of(z, parts[source])
        replace[drawing] = z.read(old_drawing)
        old_rels = parts[source].replace("worksheets/", "worksheets/_rels/") + ".rels"
        replace[f"xl/worksheets/_rels/sheet{sheet_no}.xml.rels"] = (
            z.read(old_rels).decode("utf-8").replace(old_drawing.split("/")[-1], drawing.split("/")[-1]).encode("utf-8"))
        rid = f"rIdCv{i + 1}"
        workbook = workbook.replace("</sheets>", f'<sheet name="{name}" sheetId="{sheet_id}" r:id="{rid}"/></sheets>')
        area = (ws.print_area or "$A$1:$AD$51").split("!")[-1]
        workbook = workbook.replace("</definedNames>", f'<definedName name="_xlnm.Print_Area" localSheetId="{position + i}">'
                                                       f"'{name}'!{area}</definedName></definedNames>")
        rels = rels.replace("</Relationships>", f'<Relationship Id="{rid}" Type="http://schemas.openxmlformats.org/officeDocument/'
                                                f'2006/relationships/worksheet" Target="worksheets/sheet{sheet_no}.xml"/></Relationships>')
        types = types.replace("</Types>", f'<Override PartName="/{part}" ContentType="application/vnd.openxmlformats-officedocument.'
                                          f'spreadsheetml.worksheet+xml"/><Override PartName="/{drawing}" ContentType="application/'
                                          f'vnd.openxmlformats-officedocument.drawing+xml"/></Types>')
    replace["xl/workbook.xml"] = workbook.encode("utf-8")
    replace["xl/_rels/workbook.xml.rels"] = rels.encode("utf-8")
    replace["[Content_Types].xml"] = types.encode("utf-8")
    replace[parts["INDEX"]] = _index_sheet(z.read(parts["INDEX"]).decode("utf-8"), wb["INDEX"]).encode("utf-8")
    return _rewrite(data, replace)


def _shift_rows(xml: str, after: int) -> str:
    """Every row below `after` moves down by one (cells and merged ranges)."""
    def move(ref: str) -> str:
        return re.sub(r"([A-Z]+)(\d+)", lambda m: m.group(1) + str(int(m.group(2)) + (int(m.group(2)) > after)), ref)
    xml = re.sub(r'(<row r=")(\d+)(")', lambda m: m.group(1) + str(int(m.group(2)) + (int(m.group(2)) > after)) + m.group(3), xml)
    return re.sub(r'(<(?:c r|mergeCell ref|dimension ref)=")([A-Z0-9:]+)(")', lambda m: m.group(1) + move(m.group(2)) + m.group(3), xml)


def _index_sheet(xml: str, ws) -> str:
    last = next(r for r in range(1, ws.max_row + 1) if str(ws.cell(r, 1).value) == "7")
    heads = [str(ws.cell(last, c).value or "") for c in range(1, ws.max_column + 1)]
    names = [n.replace("7", str(NUMBER), 1).replace("SWITCH", CODE) if re.match(r"7[ABC]-[MD]_", n) else n for n in heads]
    names[0], names[1], names[-1] = str(NUMBER), TITLE, "AO Control Valve Position Command 4-20 mA"
    xml = _shift_rows(xml, last)
    source = re.search(rf'<row r="{last}"[^>]*?>.*?</row>', xml, re.S).group(0)
    cells = []
    for m in re.finditer(r'<c r="([A-Z]+)\d+"([^>]*?)(?:/>|>.*?</c>)', source, re.S):
        col = openpyxl.utils.column_index_from_string(m.group(1))
        style = re.search(r'\bs="(\d+)"', m.group(2))
        cells.append(_cell_xml(f"{m.group(1)}{last + 1}", style.group(1) if style else None, names[col - 1] if col <= len(names) else None))
    row = re.match(r"<row [^>]*>", source).group(0).replace(f'r="{last}"', f'r="{last + 1}"')
    xml = xml.replace(source, source + row + "".join(cells) + "</row>")
    title = str(ws["A1"].value).replace("7 LOOP TYPES", "8 LOOP TYPES")
    style = re.search(r'<c r="A1"[^>]*?\bs="(\d+)"', xml)
    return re.sub(r'<c r="A1"[^>]*?(?:/>|>.*?</c>)', lambda _m: _cell_xml("A1", style.group(1) if style else None, title), xml, count=1, flags=re.S)


# ── the I/O Assignment standard ──────────────────────────────────────────────
def _set_cell(xml: str, ref: str, value, style: str | None) -> str:
    """Write one cell, creating the row / cell in column order when it is missing."""
    col, row = re.match(r"([A-Z]+)(\d+)", ref).groups()
    index = openpyxl.utils.column_index_from_string
    new = _cell_xml(ref, style, value)
    found = re.search(rf'<row r="{row}"(?=[ >/])[^>]*?(?:/>|>.*?</row>)', xml, re.S)
    if not found:
        later = next((m for m in re.finditer(r'<row r="(\d+)"', xml) if int(m.group(1)) > int(row)), None)
        at = later.start() if later else xml.index("</sheetData>")
        return xml[:at] + f'<row r="{row}">{new}</row>' + xml[at:]
    body = found.group(0)
    if body.endswith("/>") and "<c " not in body:
        body = body[:-2] + "></row>"
    old = re.search(rf'<c r="{ref}"(?=[ >/])[^>]*?(?:/>|>.*?</c>)', body, re.S)
    if old:
        edited = body[:old.start()] + new + body[old.end():]
    else:
        later = next((m for m in re.finditer(r'<c r="([A-Z]+)\d+"', body) if index(m.group(1)) > index(col)), None)
        at = later.start() if later else body.rindex("</row>")
        edited = body[:at] + new + body[at:]
    edited = re.sub(r'\sspans="[^"]*"', "", edited)
    return xml[:found.start()] + edited + xml[found.end():]


def _style_of(xml: str, ref: str) -> str | None:
    m = re.search(rf'<c r="{ref}"(?=[ >/])[^>]*?\bs="(\d+)"', xml)
    return m.group(1) if m else None


def add_to_master(data: bytes) -> bytes:
    z = zipfile.ZipFile(io.BytesIO(data))
    wb = openpyxl.load_workbook(io.BytesIO(data))
    look = wb["LOOKUPS"]
    if any(look.cell(r, 12).value == CODE for r in range(4, 40)):
        return data
    parts = _sheet_parts(z)
    replace: dict[str, bytes] = {}

    x = z.read(parts["LOOKUPS"]).decode("utf-8")
    for ref, value, like in (("E11", CODE, "E10"), ("K11", NUMBER, "K10"), ("L11", CODE, "L10"), ("M11", DESCRIPTION, "M10")):
        x = _set_cell(x, ref, value, _style_of(x, like))
    x = re.sub(r'(<dimension ref="A1:[A-Z]+)10"', r'\g<1>11"', x)
    replace[parts["LOOKUPS"]] = x.encode("utf-8")

    workbook = z.read("xl/workbook.xml").decode("utf-8")
    for name in ("L_LT", "LT_CODE", "LT_NO"):
        workbook, n = re.subn(rf'(<definedName [^>]*name="{name}"[^>]*>[^<]*?\$[A-Z]+\$4:\$[A-Z]+\$)10(</definedName>)', r"\g<1>11\2", workbook)
        assert n == 1, name
    replace["xl/workbook.xml"] = workbook.encode("utf-8")
    io_sheet = z.read(parts["IO_ASSIGNMENT"]).decode("utf-8")
    if "$E$4:$E$10" in io_sheet:
        replace[parts["IO_ASSIGNMENT"]] = io_sheet.replace("$E$4:$E$10", "$E$4:$E$11").encode("utf-8")

    # TYPICAL_MATRIX: the new column goes before CONDITION, with the AI 2-wire requirements (same wiring path)
    matrix = wb["TYPICAL_MATRIX"]
    header = next(r for r in range(1, 20) if matrix.cell(r, 2).value == "FIELD CODE")
    start = next(r for r in range(header, matrix.max_row + 1) if str(matrix.cell(r, 1).value or "").startswith("42 LOOP TYPICALS"))
    x = z.read(parts["TYPICAL_MATRIX"]).decode("utf-8")
    for r in range(header, start):
        condition, ai = matrix.cell(r, 11).value, matrix.cell(r, 4).value
        if condition is None and ai is None:
            continue
        condition_style, ai_style = _style_of(x, f"K{r}"), _style_of(x, f"D{r}")
        x = _set_cell(x, f"L{r}", condition, condition_style)
        x = _set_cell(x, f"K{r}", CODE if r == header else ai, ai_style)
    x = _set_cell(x, f"A{start}", str(matrix.cell(start, 1).value).replace("42 LOOP TYPICALS", "48 LOOP TYPICALS"), _style_of(x, f"A{start}"))
    end = matrix.max_row
    pattern = [r for r in range(start, end + 1) if re.match(r"1[ABC]-[MD]$", str(matrix.cell(r, 1).value or ""))]
    for i, r in enumerate(pattern, 1):
        row = [matrix.cell(r, c).value for c in range(1, 6)]
        values = [row[0].replace("1", str(NUMBER), 1), f"{CODE} - {DESCRIPTION}", row[2], row[3], row[4].replace("1", str(NUMBER), 1).replace("AI-2W", CODE)]
        for c, value in enumerate(values, 1):
            letter = openpyxl.utils.get_column_letter(c)
            x = _set_cell(x, f"{letter}{end + i}", value, _style_of(x, f"{letter}{r}"))
    x = re.sub(r'<dimension ref="A1:K\d+"', f'<dimension ref="A1:L{end + len(pattern)}"', x)
    # column widths: the types keep 11, the CONDITION column moves one to the right
    x = re.sub(r'(<col [^>]*?max=")10("[^>]*?min="4"[^>]*?/>)', r"\g<1>11\2", x)
    x = re.sub(r'(<col [^>]*?max=")11("[^>]*?min=")11("[^>]*?/>)', r"\g<1>12\g<2>12\3", x)
    replace[parts["TYPICAL_MATRIX"]] = x.encode("utf-8")

    guide = wb["COLUMN_GUIDE"]
    x = z.read(parts["COLUMN_GUIDE"]).decode("utf-8")
    for row in guide.iter_rows():
        for cell in row:
            if cell.value == "List of 7 loop types":
                x = _set_cell(x, cell.coordinate, "List of 8 loop types", _style_of(x, cell.coordinate))
    replace[parts["COLUMN_GUIDE"]] = x.encode("utf-8")
    return _rewrite(data, replace)


if __name__ == "__main__":
    for path, build in ((TEMPLATES, add_templates), (MASTER, add_to_master)):
        before = path.read_bytes()
        after = build(before)
        if after != before:
            path.write_bytes(after)
        print(path.name, "updated" if after != before else "already has " + CODE)
