"""Output formatting of the Instrument List and I/O List data sheets: borders, fonts, alignment, sizes, A3 print setup."""
import io
import sys
from pathlib import Path

import openpyxl
import pandas as pd
import pytest
from openpyxl.utils import get_column_letter

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from utils import deliverable_output as DO  # noqa: E402
from utils.generators import generate_instrument_list, generate_io_list  # noqa: E402
from utils.io_list_document import load_standard_template  # noqa: E402
from utils.list_format import column_alignment, scale_note  # noqa: E402

LONG = "RAW EFFLUENT TRANSFER PUMP DISCHARGE HEADER FLOW MEASUREMENT UPSTREAM OF THE TERTIARY TREATMENT BLOCK"
DF = pd.DataFrame({
    "S.NO": list(range(1, 121)),
    "TAG NO": [f"200-FIT-{20100 + i}" for i in range(119)] + ["200-SP-FCV-205011-AB"],
    "EQUIPMENT DESCRIPTION": [LONG if i % 2 else "SUMP" for i in range(120)],
    "SIGNAL I/O TYPE": ["AI", "DI"] * 60,
    "REMARKS": [None] * 120,
})
COLS = list(DF.columns)


def sheet_of(data: bytes, name: str):
    return openpyxl.load_workbook(io.BytesIO(data))[name]


def outputs():
    il = generate_instrument_list(DF, COLS)[0]
    il_t = generate_instrument_list(DF, COLS, template_wb=openpyxl.Workbook())[0]
    io_ = generate_io_list(DF, COLS, template_wb=load_standard_template())[0]
    return {"instrument list": sheet_of(il, "Sheet1"), "instrument list on a template": sheet_of(il_t, "Instrument List"),
            "io list": sheet_of(io_, "IO List")}


@pytest.fixture(scope="module", params=["instrument list", "instrument list on a template", "io list"])
def ws(request):
    return outputs()[request.param]


def test_a3_landscape_one_page_wide_with_repeating_headings(ws):
    ps = ws.page_setup
    assert (str(ps.paperSize), ps.orientation, ps.fitToWidth, ps.fitToHeight) == ("8", "landscape", 1, 0)
    assert ws.sheet_properties.pageSetUpPr.fitToPage and ps.pageOrder == "downThenOver"
    assert ws.print_title_rows == "$1:$1"
    assert str(ws.print_area).split("!")[-1] == "$A$1:$E$121"
    po = ws.print_options
    assert po.horizontalCentered and not po.verticalCentered and not po.gridLines and not po.headings


def test_thick_heading_borders_and_thin_grid_on_every_cell_including_blanks(ws):
    for row in ws.iter_rows():
        want = "thick" if row[0].row == 1 else "thin"
        for c in row:
            assert {c.border.left.style, c.border.right.style, c.border.top.style, c.border.bottom.style} == {want}, c.coordinate
    assert (ws.max_row, ws.max_column) == (121, 5)              # nothing is styled outside the table


def test_heading_is_bold_and_one_point_larger(ws):
    assert ws["A1"].font.b and ws["A1"].font.sz == ws["A2"].font.sz + 1 and ws["A2"].font.sz == 14
    assert ws["A1"].font.name == ws["A2"].font.name == "Calibri"


def test_alignment_and_wrapping(ws):
    assert [ws.cell(2, c).alignment.horizontal for c in range(1, 6)] == ["center", "center", "left", "center", "left"]
    assert all(c.alignment.wrap_text and c.alignment.vertical == "center" for row in ws.iter_rows() for c in row)


def test_widths_follow_the_content_and_long_text_gets_taller_rows(ws):
    w = [ws.column_dimensions[get_column_letter(c)].width for c in range(1, 6)]
    assert w[0] < w[1] < w[2] <= 55
    assert ws.row_dimensions[3].height > ws.row_dimensions[2].height >= 20      # row 3 holds the long description


def test_data_is_written_unchanged(ws):
    got = [[ws.cell(r, c).value for c in range(1, 6)] for r in range(2, 122)]
    assert got == DF.astype(object).where(DF.notna(), None).values.tolist()


def test_pdf_preparation_leaves_the_list_sheet_as_in_excel():
    data = generate_instrument_list(DF, COLS)[0]
    kept = sheet_of(DO.prepare_for_print(data, ("Sheet1",)), "Sheet1")
    assert kept["A1"].border.left.style == "thick" and kept.row_dimensions[2].height == sheet_of(data, "Sheet1").row_dimensions[2].height


def test_alignment_of_columns_that_are_not_known_by_name():
    assert column_alignment("VENDOR COLUMN", ["12.5", "7", "-"]) == "center"
    assert column_alignment("VENDOR COLUMN", ["PUMP IS RUNNING IN AUTO"] * 3) == "left"
    assert column_alignment("VENDOR COLUMN", ["MCC", "PLC"]) == "center"


def test_a_very_small_print_size_is_reported():
    assert scale_note({"columns": 76, "font_pt": 2.9}).startswith("76 columns")
    assert scale_note({"columns": 6, "font_pt": 11.0}) == ""
