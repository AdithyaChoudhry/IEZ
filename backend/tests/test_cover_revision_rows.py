"""A generated cover sheet lists only the revisions that were entered: the sample rows of the template never reach it."""
import io

import openpyxl
import pytest

from utils.coversheet_generator import MAX_REVISIONS, TEMPLATE_PATH, _REVISION_ROWS, build_preview, generate_cover_sheet

SAMPLES = ("04.02.2026", "10.09.2025", "AKB")


def revisions(n):
    return [{"rev_no": f"R{i}", "date": f"0{i + 1}-06-2026", "description": f"ISSUE {i}", "prepared_by": "AB",
             "checked_by": "CD", "approved_by": "EF"} for i in range(n)]


def rows_of(data: bytes):
    ws = openpyxl.load_workbook(io.BytesIO(data)).worksheets[0]
    return ws, {r: [ws[f"{c}{r}"].value for c in "ABCILO"] for r in _REVISION_ROWS}


@pytest.mark.parametrize("n", range(1, MAX_REVISIONS + 1))
def test_only_the_entered_revisions_are_on_the_cover(n):
    data, _name, err = generate_cover_sheet({"client": "ACME"}, revisions(n))
    assert err is None, err
    ws, rows = rows_of(data)
    for i, r in enumerate(_REVISION_ROWS):
        if i < n:
            assert rows[r] == [f"R{i}", f"0{i + 1}-06-2026", f"ISSUE {i}", "AB", "CD", "EF"]
        else:
            assert rows[r] == [None] * 6
    assert ws["A24"].value == "REV" and ws["C24"].value == "DESCRIPTION"
    assert not [c.value for row in ws.iter_rows() for c in row if str(c.value).strip() in SAMPLES]


def test_the_preview_shows_no_sample_revision_either():
    preview, err = build_preview({"client": "ACME"}, revisions(1))
    assert err is None, err
    assert not [s for s in SAMPLES if s in str(preview["layout"])]


def test_an_uploaded_template_of_another_layout_keeps_its_own_cells():
    wb = openpyxl.load_workbook(TEMPLATE_PATH)
    ws = wb.worksheets[0]
    ws["A24"] = "NOTES"
    buf = io.BytesIO()
    wb.save(buf)
    data, _name, err = generate_cover_sheet({"client": "ACME"}, revisions(1), template_bytes=buf.getvalue())
    assert err is None, err
    assert rows_of(data)[1][20][2] == "ISSUED FOR APPROVAL"


def test_an_uploaded_copy_of_the_standard_template_is_cleared_too():
    data, _name, err = generate_cover_sheet({"client": "ACME"}, revisions(1), template_bytes=open(TEMPLATE_PATH, "rb").read())
    assert err is None, err
    assert rows_of(data)[1][20] == [None] * 6
