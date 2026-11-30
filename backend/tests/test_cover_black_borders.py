"""Every cover sheet line is black, and a cover keeps its colours inside any other workbook. The template draws its thin lines
with palette number 10: grey in its own workbook, red in the default palette. All data here is made up."""
import io
from pathlib import Path

import openpyxl
import pytest
from openpyxl.styles import Border, PatternFill, Side
from openpyxl.styles.colors import Color

from utils import deliverable_output as DO
from utils.coversheet_generator import TEMPLATE_PATH, build_preview, generate_cover_sheet

REVS = [{"rev_no": "0", "date": "30-11-2026", "description": "x", "prepared_by": "AB", "checked_by": "CD", "approved_by": "EF"}]
LOOP_TEMPLATES = Path(__file__).resolve().parents[1] / "app" / "templates" / "loop_wiring" / "LOOP_TYPICAL_TEMPLATES_FINAL_CORRECTED.xlsx"


def cover(**kw) -> bytes:
    data, _name, err = generate_cover_sheet({"client": "ACME"}, REVS, **kw)
    assert err is None, err
    return data


def colours(ws):
    lines, others = [], []
    for row in ws.iter_rows():
        for c in row:
            for n in ("left", "right", "top", "bottom"):
                s = getattr(c.border, n)
                if s is not None and s.style:
                    lines.append((s.color.type, str(s.color.rgb)) if s.color is not None else None)
            if c.fill.fill_type:
                others.append(("fill", c.fill.fgColor.type, str(c.fill.fgColor.rgb)[-6:] if c.fill.fgColor.type == "rgb" else None))
            if c.value not in (None, "") and c.font.color is not None:
                others.append(("font", c.font.color.type, str(c.font.color.rgb)[-6:] if c.font.color.type == "rgb" else None))
    return lines, others


def assert_black_and_white(ws):
    lines, others = colours(ws)
    assert len(lines) > 100 and set(lines) == {("rgb", "FF000000")}, set(lines)
    assert set(others) <= {("fill", "rgb", "FFFFFF"), ("font", "rgb", "000000")}, set(others)


def test_the_generated_cover_has_only_black_lines():
    assert_black_and_white(openpyxl.load_workbook(io.BytesIO(cover())).worksheets[0])


def _default_palette() -> bytes:
    wb = openpyxl.Workbook()
    wb.active["A1"] = "x"
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


@pytest.mark.parametrize("workbook", ["default", "loop"])
def test_inside_another_workbook_no_line_turns_red(workbook):
    target = _default_palette() if workbook == "default" else LOOP_TEMPLATES.read_bytes()
    out, title = DO.insert_cover(target, cover())
    assert_black_and_white(openpyxl.load_workbook(io.BytesIO(out))[title])


def test_a_cover_with_palette_colours_keeps_them_in_another_workbook():
    """A cover that was not made by this generator (palette numbers still in it) is copied with its own colours."""
    out, title = DO.insert_cover(_default_palette(), open(TEMPLATE_PATH, "rb").read())
    ws = openpyxl.load_workbook(io.BytesIO(out))[title]
    lines, others = colours(ws)
    assert ("rgb", "FFAAAAAA") in lines and ("rgb", "FF000000") in lines and all(l[0] == "rgb" for l in lines)
    assert ("fill", "rgb", "FFFFFF") in others and not [o for o in others if o[1] == "indexed"]


def test_an_uploaded_template_with_red_lines_comes_out_black():
    wb = openpyxl.load_workbook(TEMPLATE_PATH)
    ws = wb.worksheets[0]
    red = Side(style="thin", color="FFFF0000")
    ws["A6"].border = Border(left=red, right=red, top=red, bottom=red)
    ws["F6"].fill = PatternFill("solid", fgColor=Color(indexed=10))
    buf = io.BytesIO()
    wb.save(buf)
    lines, _ = colours(openpyxl.load_workbook(io.BytesIO(cover(template_bytes=buf.getvalue()))).worksheets[0])
    assert set(lines) == {("rgb", "FF000000")}


def test_the_preview_shows_black_lines():
    preview, err = build_preview({"client": "ACME"}, REVS)
    assert err is None, err
    text = str(preview["layout"]).upper()
    assert "#AAAAAA" not in text and "#FF0000" not in text
    sides = [side for cell in preview["layout"]["cells"] for side in cell["style"]["border"].values() if side]
    assert sides and {s["color"].upper() for s in sides} == {"#000000"}
