"""The finishing step of the Datasheet Generator: no Index sheet, a black-and-white cover, header cells that show real
values, an annexure wide enough to read, and a document that LibreOffice shows like Excel does. All data here is made up."""
import io
import json
import re
import sys
import zipfile
from pathlib import Path
from types import SimpleNamespace

import openpyxl
import pytest
from openpyxl.styles import Border, Font, PatternFill, Side
from sqlalchemy.orm import sessionmaker

import app.database as database
import app.models.deliverable_cover  # noqa: F401  (register the table)
import app.models.mdl  # noqa: F401
from utils import datasheet_library as DL
from utils import deliverable_output as DO
from utils.coversheet_generator import generate_cover_sheet
from utils.datasheet_submission import finish, finish_package

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_datasheet_library import iodb_for, tags_for  # noqa: E402

REV = {"rev_no": "0", "date": "2026-11-27", "description": "ISSUED FOR REVIEW", "prepared_by": "AB", "checked_by": "CD",
       "approved_by": "EF"}
CTX = {"standard": True, "revision_count": 1,
       "values": {"client": "ACME", "consultant": "PMC LTD", "project": "DEMO PROJECT", "vatech_doc_no": "J1-P1-I0003-117",
                  "rev": "0", "prepared_by": "AB", "date": "2026-11-27"}}
N = 6


def cover() -> bytes:
    data, _name, err = generate_cover_sheet({"client": "ACME", "pmc": "PMC LTD", "contractor": "EPC",
                                             "project_description": "DEMO PROJECT", "job_no": "J1"}, [REV])
    assert err is None, err
    return data


def document(tid: str, header=None) -> bytes:
    out, _name, err, failed = DL.generate(tid, iodb_for(tid, N), tags_for(tid, N), {}, None, header or {})
    assert err is None and not failed
    return out


@pytest.fixture(scope="module")
def radar():
    raw = DO.insert_cover(document("lt_radar"), cover())[0]
    return raw, finish(raw, {}, CTX)


def sheet(data: bytes, name: str):
    return openpyxl.load_workbook(io.BytesIO(data))[name]


def texts(ws):
    return [str(c.value) for row in ws.iter_rows() for c in row if c.value not in (None, "")]


# ── what is in the document ──────────────────────────────────────────────────
def test_no_index_sheet_and_no_links_to_other_files(radar):
    wb = openpyxl.load_workbook(io.BytesIO(radar[1]))
    assert wb.sheetnames == ["COVER SHEET", "LT-RADAR", "ANNEXURE-I", "SPARE"]
    assert not [n for n in zipfile.ZipFile(io.BytesIO(radar[1])).namelist() if "externalLink" in n]
    assert not [c.value for ws in wb for row in ws.iter_rows() for c in row
                if isinstance(c.value, str) and c.value.startswith("=") and "!" in c.value]


def test_an_index_sheet_is_dropped_even_when_the_generator_left_one():
    wb = openpyxl.Workbook()
    wb.active.title = "INDEX"
    wb.create_sheet("DATASHEET")["B9"] = "Tag No"
    buf = io.BytesIO()
    wb.save(buf)
    assert openpyxl.load_workbook(io.BytesIO(finish(buf.getvalue()))).sheetnames == ["DATASHEET"]


def test_the_cover_has_no_highlight_and_only_black_text_and_borders(radar):
    ws = sheet(radar[1], "COVER SHEET")
    filled, coloured = [], []
    for row in ws.iter_rows():
        for c in row:
            if c.fill.fill_type:
                filled.append(c.coordinate)
            if c.value not in (None, "") and c.font.color.rgb != "FF000000":
                coloured.append(c.coordinate)
            for s in (c.border.left, c.border.right, c.border.top, c.border.bottom):
                if s is not None and s.style and (s.color is None or s.color.type != "rgb" or s.color.rgb != "FF000000"):
                    coloured.append(c.coordinate)
    assert not filled and not coloured


def test_the_cover_lists_only_the_entered_revisions(radar):
    before, after = sheet(radar[0], "COVER SHEET"), sheet(radar[1], "COVER SHEET")
    assert before["C20"].value == "ISSUED FOR APPROVAL"          # the template's sample row, never part of a document
    assert after["C20"].value is None and after["A20"].value is None
    assert after["C22"].value == "ISSUED FOR REVIEW" and after["A24"].value == "REV"


def test_header_cells_show_the_cover_values(radar):
    ws = sheet(radar[1], "LT-RADAR")
    assert [ws[a].value for a in ("B5", "B6", "B7", "B8")] == ["ACME", "PMC LTD", "DEMO PROJECT", None]
    assert ws["B62"].value == "J1-P1-I0003-117" and ws["B60"].value is None and str(ws["E61"].value) == "0"
    assert ws["G62"].value == "AB" and ws["I62"].value == "2026-11-27"
    annex = texts(sheet(radar[1], "ANNEXURE-I"))
    assert "ACME" in annex and "J1-P1-I0003-117" in annex
    spare = texts(sheet(radar[1], "SPARE"))
    assert "CLIENT DOC. NO." in spare and "VA TECH DOC. NO." in spare and "J1-P1-I0003-117" in spare


def test_what_was_typed_on_the_datasheet_screen_wins_over_the_cover():
    header = {"client": "TYPED CLIENT", "client_doc_no": "C-77", "plant": "UNIT 5"}
    raw = DO.insert_cover(document("lt_radar", header), cover())[0]
    ws = sheet(finish(raw, header, CTX), "LT-RADAR")
    assert [ws["B5"].value, ws["B8"].value, ws["B60"].value] == ["TYPED CLIENT", "UNIT 5", "C-77"]


def test_without_a_project_cover_the_templates_own_cover_stays():
    out = finish(document("lt_radar", {"client": "ACME"}), {"client": "ACME"}, None)
    assert sheet(out, "LT-RADAR")["B5"].value == "ACME"
    assert "COVER SHEET" in openpyxl.load_workbook(io.BytesIO(out)).sheetnames


# ── the annexure ─────────────────────────────────────────────────────────────
def test_annexure_columns_fit_their_text_and_remarks_is_wide_and_wrapped(radar):
    before, after = sheet(radar[0], "ANNEXURE-I"), sheet(radar[1], "ANNEXURE-I")
    assert after.column_dimensions["AE"].width > 1.7 * before.column_dimensions["AE"].width
    tag = next(c for row in after.iter_rows() for c in row if c.value == "LT-RADAR-101" or str(c.value).endswith("-101"))
    assert after.column_dimensions[tag.column_letter].width * 5.25 > len(str(tag.value)) * tag.font.sz * 0.55
    for r in range(12, 12 + N):
        assert after.cell(r, 31).alignment.wrap_text and after.cell(r, 2).alignment.wrap_text
        assert after.row_dimensions[r].height >= 2 * after.cell(r, 2).font.sz
    assert after.column_dimensions["AE"].width >= 55
    assert after.page_setup.fitToWidth == 1 and after.page_setup.fitToHeight == 0 and after.page_setup.orientation == "landscape"
    assert after.sheet_properties.pageSetUpPr.fitToPage
    assert after.print_area.endswith(f"$AE${11 + N}")


def test_every_template_column_is_spelled_out_once():
    out = finish(document("lt_radar"), {}, None)
    xml = zipfile.ZipFile(io.BytesIO(out))
    for name in xml.namelist():
        if name.startswith("xl/worksheets/sheet"):
            spans = [(int(a), int(b)) for a, b in re.findall(r'<col [^>]*?min="(\d+)" max="(\d+)"', xml.read(name).decode())]
            assert all(a[1] < b[0] for a, b in zip(sorted(spans), sorted(spans)[1:])), name   # overlapping ranges = repair prompt


@pytest.mark.parametrize("tid", ["an_ph", "an_do", "tt", "te_rtd", "pg_bourdon", "lt_radar_sop", "lt_gwr", "an_toc"])
def test_other_layouts_finish_without_highlights(tid):
    raw = document(tid)
    out = finish(raw, {}, CTX)
    wb = openpyxl.load_workbook(io.BytesIO(out))
    assert "INDEX" not in wb.sheetnames
    assert set(tags_for(tid, N)) <= {c.value for ws in wb for row in ws.iter_rows() for c in row}
    colours = {str(c.fill.fgColor.rgb if c.fill.fgColor.type == "rgb" else wb._colors[c.fill.fgColor.indexed])[-6:]
               for ws in wb for row in ws.iter_rows() for c in row if c.fill.fill_type}
    assert colours <= {"FFFF99", "FFFFCC"}
    assert "STAMPING AREA" not in texts(wb[wb.sheetnames[-1]])


# ── LibreOffice shows what Excel shows ───────────────────────────────────────
def test_cell_formats_are_applied_and_do_not_inherit_shaded_named_styles(radar):
    styles = zipfile.ZipFile(io.BytesIO(radar[1])).read("xl/styles.xml").decode()
    formats = re.findall(r"<xf\b[^>]*>", re.search(r"<cellXfs.*?</cellXfs>", styles, re.S).group(0))
    assert formats and all('applyBorder="1"' in f and 'applyFill="1"' in f and 'xfId="0"' in f for f in formats)


def test_a_zip_of_individual_datasheets_is_finished_file_by_file():
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "LT-EG"
    ws["A5"], ws["B5"] = "CLIENT", "XXXXXX"
    ws["B9"], ws["F9"] = "Tag No", "LT-1"
    ws["F9"].fill = PatternFill("solid", fgColor="FF00FF00")
    ws["F9"].font = Font(color="FFFF0000")
    ws["F9"].border = Border(left=Side(style="thin"))
    one = io.BytesIO()
    wb.save(one)
    package = io.BytesIO()
    with zipfile.ZipFile(package, "w") as z:
        z.writestr("LT-1 Datasheet.xlsx", one.getvalue())
    out = finish_package(package.getvalue(), "Datasheets.zip", {"client": "ACME"}, None)
    member = zipfile.ZipFile(io.BytesIO(out)).read("LT-1 Datasheet.xlsx")
    ws = openpyxl.load_workbook(io.BytesIO(member)).active
    assert ws["B5"].value == "ACME" and ws["F9"].value == "LT-1"
    assert ws["F9"].fill.fill_type is None and ws["F9"].font.color.rgb == "FF000000"


# ── through the deliverable step ─────────────────────────────────────────────
@pytest.fixture()
def saved_cover(engine, db, monkeypatch):
    from app.routers import deliverables
    from app.services import deliverable_covers as DC
    monkeypatch.setattr(database, "SessionLocal", sessionmaker(bind=engine))
    monkeypatch.setattr(deliverables, "SessionLocal", sessionmaker(bind=engine))
    record = {"document_number": "J1-P1-I0003-117", "document_name": "Level Transmitter Datasheet"}
    monkeypatch.setattr(DC, "resolve", lambda *a, **k: {"status": "AVAILABLE", "message": "", "doc_label": "Datasheet",
                                                        "project_id": "P", "revision": "0", "record": record,
                                                        "doc_type": "datasheet", "sub_key": "lt_radar"})
    monkeypatch.setattr(DC, "details", lambda *a, **k: {"project_info": {"client": "ACME", "pmc": "PMC LTD",
                                                                         "project_description": "DEMO PROJECT"},
                                                        "revisions": [REV]})
    monkeypatch.setattr(DC, "cover_workbook", lambda *a, **k: (cover(), []))
    return deliverables


def test_finalize_hands_the_cover_values_to_the_finisher_and_keeps_its_print_layout(saved_cover):
    raw = document("lt_radar")
    data, name, info = saved_cover.finalize("u1", "datasheet", "P", raw, "x.xlsx", sub_key="lt_radar",
                                            finisher=lambda d, n, ctx: finish_package(d, n, {}, ctx))
    assert info["applied"] and name.endswith(".xlsx")
    assert sheet(data, "LT-RADAR")["B5"].value == "ACME" and sheet(data, "COVER SHEET")["C20"].value is None
    kept = saved_cover._outputs[("u1", "datasheet")]
    assert kept["bytes"] == data and kept["prepare_pdf"] is False


def test_a_failing_finisher_never_loses_the_document(saved_cover):
    def boom(*_):
        raise RuntimeError("no")
    data, _name, info = saved_cover.finalize("u2", "datasheet", "P", document("lt_radar"), "x.xlsx", finisher=boom)
    assert "LT-RADAR" in openpyxl.load_workbook(io.BytesIO(data)).sheetnames
    assert any("formatting could not be applied" in w for w in info["warnings"])
    assert saved_cover._outputs[("u2", "datasheet")]["prepare_pdf"] is True
