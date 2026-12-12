"""Cover sheet: replacing mapped formula cells, user-defined mappings and their saved configuration."""
import datetime as dt
import io
import json
import re
import zipfile
from types import SimpleNamespace

import openpyxl
import pytest
from openpyxl.drawing.image import Image as XLImage
from openpyxl.styles import Border, Font, PatternFill, Side

import app.models.cover_mapping  # noqa: F401  (register the table before the test database is made)
from utils.coversheet_builder import fill_excel
from utils.coversheet_excel_fill import FillError, fill_template

VALUES = {"document_number": "10P900-B0001-001", "document_description": "INSTRUMENT LIST", "revision": "01",
          "date": "", "prepared_by": "", "checked_by": "", "approved_by": ""}


def png() -> io.BytesIO:
    from PIL import Image
    b = io.BytesIO()
    Image.new("RGB", (40, 20), (200, 30, 30)).save(b, "PNG")
    b.seek(0)
    return b


def template(extra=None) -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Cover"
    ws["B2"] = "Doc"
    ws["M23"] = "=A23"                       # the revision box repeats the history table
    ws["M24"] = "=A24"
    ws["M24"].number_format = "dd-mmm-yy"
    ws["A23"] = "A"
    ws["B8"] = "OLD PROJECT"
    ws["B9"], ws["B10"], ws["B11"] = 7, dt.datetime(2020, 1, 1), "<<client>>"
    ws["N23"] = "=1+1"                       # never mapped
    ws["P23"] = "=M23"
    ws.merge_cells("B15:E16")
    ws["B8"].font = Font(name="Arial", bold=True, size=15)
    ws["B8"].fill = PatternFill("solid", fgColor="FFDDEEFF")
    ws["B8"].border = Border(bottom=Side(style="medium"))
    ws.column_dimensions["B"].width, ws.row_dimensions[8].height = 33, 27
    ws.page_setup.orientation = "landscape"
    ws.add_image(XLImage(png()), "H2")
    other = wb.create_sheet("Page 2")
    other["A1"] = "Second page"
    other["C3"] = "=1+2"
    other.add_image(XLImage(png()), "E2")
    wb.create_sheet("Notes")["A1"] = "unused"
    if extra:
        extra(wb)
    b = io.BytesIO()
    wb.save(b)
    return b.getvalue()


def mapping(**cells) -> dict:
    cells = {"document_number": "C2", "document_description": "D2", "revision": "M23", **cells}
    return {k: {"targets": [{"cell": v, "confirmed": True, "mode": "replace"}]} for k, v in cells.items()}


def custom(name, cell, value, sheet="Cover"):
    return {"name": name, "cell": cell, "value": value, "sheet": sheet}


def fill(mappings=None, entries=None, data=None, values=VALUES, **kw):
    out, warnings = fill_template(data or template(), "Cover", mappings or mapping(), values, custom=entries, explicit_mapping=True, **kw)
    return openpyxl.load_workbook(io.BytesIO(out)), warnings, out


def test_a_mapped_formula_cell_takes_the_value_and_keeps_leading_zeros():
    data = template()
    before = bytes(data)
    wb, warnings, _ = fill(data=data)
    ws = wb["Cover"]
    assert ws["M23"].value == "01" and ws["M23"].data_type == "s"
    assert ws["N23"].value == "=1+1" and ws["P23"].value == "=M23"                    # unmapped formulas stay
    assert data == before
    assert any("Cover!M23 held the formula =A23" in w for w in warnings)


def test_the_automatic_use_of_a_template_still_refuses_a_formula_cell():
    with pytest.raises(FillError, match="M23 contains a formula"):
        fill_template(template(), "Cover", mapping(), VALUES)


def test_a_date_formatted_formula_cell_receives_a_real_date():
    wb, _, _ = fill(mapping(date="M24"), values={**VALUES, "date": "2026-12-12"})
    assert wb["Cover"]["M24"].value == dt.datetime(2026, 12, 12) and wb["Cover"]["M24"].number_format == "dd-mmm-yy"


def test_custom_values_replace_text_numbers_dates_placeholders_formulas_and_empty_cells():
    entries = [custom("Project Name", "B8", "Demo Treatment Plant"), custom("Count", "B9", "12"), custom("Old date", "B10", "12-Dec-2026"),
               custom("Client", "B11", "Demo Water Board"), custom("Contract heading", "B12", "CONTRACT NUMBER"),
               custom("Contract", "M12", "EPC/2026/001"), custom("Code", "M13", "000123"), custom("Total", "N24", "=cmd()"),
               custom("Capacity", "$b$13", "100 MLD")]
    wb, _, _ = fill(entries=entries)
    ws = wb["Cover"]
    assert [ws[c].value for c in ("B8", "B9", "B10", "B11", "B12", "M12", "M13", "B13")] == \
        ["Demo Treatment Plant", 12, "12-Dec-2026", "Demo Water Board", "CONTRACT NUMBER", "EPC/2026/001", "000123", "100 MLD"]
    assert ws["N24"].value == "=cmd()" and ws["N24"].data_type == "s"                 # typed text is never a formula
    assert "Contract heading" not in [c.value for row in ws.iter_rows() for c in row]   # the header name itself is not written


def test_a_long_number_is_not_turned_into_a_rounded_excel_number():
    wb, _, _ = fill(entries=[custom("Account", "B9", "123456789012345678")])
    assert wb["Cover"]["B9"].value == "123456789012345678"


def test_a_merged_range_is_written_at_its_anchor_and_stays_merged():
    wb, _, _ = fill(entries=[custom("In the merge", "D16", "X1")])
    assert wb["Cover"]["B15"].value == "X1" and "B15:E16" in [str(m) for m in wb["Cover"].merged_cells.ranges]


@pytest.mark.parametrize("entries,needle", [
    ([custom("A", "M15", "1"), custom("B", "M15", "2")], "A and B are mapped to the same cell M15"),
    ([custom("A", "B15", "1"), custom("B", "E16", "2")], "same cell B15"),                  # one merged range
    ([custom("Contract", "C2", "1")], "Document Number and Contract are mapped to the same cell C2"),
    ([custom("Same", "M15", "1"), custom("Same", "M15", "2")], "Same and Same (2)"),
])
def test_two_mappings_of_one_cell_are_refused(entries, needle):
    with pytest.raises(FillError, match=re.escape(needle)):
        fill(entries=entries)


def test_two_standard_fields_on_one_cell_are_refused():
    with pytest.raises(FillError, match="mapped to the same cell C2"):
        fill(mapping(revision="C2"))


def test_the_same_address_on_another_sheet_is_no_conflict_and_that_sheet_is_kept_intact():
    wb, warnings, out = fill(entries=[custom("Code", "C2", "P2 value", "Page 2")])
    assert wb.sheetnames == ["Cover", "Page 2"] and wb.active.title == "Cover"
    assert wb["Page 2"]["C2"].value == "P2 value" and wb["Page 2"]["C3"].value == "=1+2" and wb["Cover"]["C2"].value == "10P900-B0001-001"
    assert len(wb["Page 2"]._images) == 1 and len(wb["Cover"]._images) == 1
    assert any("also holds Page 2" in w for w in warnings)


def test_formatting_merges_sizes_logo_and_page_setup_are_preserved():
    src = openpyxl.load_workbook(io.BytesIO(template()))["Cover"]
    wb, _, out = fill(entries=[custom("Project Name", "B8", "NEW")])
    ws = wb["Cover"]
    assert repr(ws["B8"].font) == repr(src["B8"].font) and repr(ws["B8"].fill) == repr(src["B8"].fill) and ws["B8"].border.bottom.style == "medium"
    assert ws.column_dimensions["B"].width == 33 and ws.row_dimensions[8].height == 27 and ws.page_setup.orientation == "landscape"
    assert sorted(map(str, ws.merged_cells.ranges)) == sorted(map(str, src.merged_cells.ranges))
    assert any(n.startswith("xl/media/") for n in zipfile.ZipFile(io.BytesIO(out)).namelist())


def test_a_custom_value_in_the_cleared_revision_table_survives():
    def history(wb):
        ws = wb["Cover"]
        ws["A30"], ws["B30"], ws["C30"], ws["D30"] = "REV", "DATE", "PREPARED BY", "CHECKED BY"
        ws["A29"], ws["B29"], ws["A28"], ws["B28"] = "0", "01.01.2020", "Z", "02.02.2019"
    wb, _, _ = fill(entries=[custom("Earlier issue", "A28", "00")], data=template(history))
    assert wb["Cover"]["A28"].value == "00"


@pytest.mark.parametrize("entry,needle", [
    (custom("", "B8", "1"), "mapping header name"), (custom("A", "", "1"), "choose the target cell"),
    (custom("A", "B2:C3", "1"), "not a single cell"), (custom("A", "XFD1048576", "1"), "beyond IV2000"),
    (custom("A", "B8", "  "), "enter the value"), (custom("A", "B8", "1", "Missing"), "was not found"),
    (custom("A", "B8", "bad\x01"), "cannot store"),
])
def test_unusable_custom_mappings_are_explained(entry, needle):
    with pytest.raises(FillError, match=needle):
        fill(entries=[entry])


def test_a_value_outside_the_print_area_is_reported():
    def area(wb):
        wb["Cover"].print_area = "A1:P30"
    _, warnings, _ = fill(entries=[custom("Far", "AB105", "x")], data=template(area))
    assert any("outside the print area" in w for w in warnings)


def test_builder_description_replaces_a_formula_and_shares_the_checks():
    fields = {"document_number": mapping()["document_number"], "document_name": mapping()["document_description"],
              "document_description": {"targets": [{"cell": "M23", "confirmed": True}]}}
    values = {"document_number": "N1", "document_name": "T", "document_description": "DESC"}
    out, _ = fill_excel(template(), "Cover", fields, values, {}, custom=[custom("P", "B8", "v")])
    ws = openpyxl.load_workbook(io.BytesIO(out))["Cover"]
    assert (ws["M23"].value, ws["B8"].value) == ("DESC", "v")
    with pytest.raises(FillError, match="Document Description and P"):
        fill_excel(template(), "Cover", fields, values, {}, custom=[custom("P", "M23", "v")])


@pytest.mark.parametrize("libreoffice", [True, False])
def test_the_pdf_has_one_page_for_each_written_sheet(libreoffice, monkeypatch):
    import pypdfium2
    from utils import coversheet_render as R
    if libreoffice and not R.soffice_path():
        pytest.skip("LibreOffice is not installed")
    if not libreoffice:
        monkeypatch.setattr(R, "soffice_path", lambda: None)

    def areas(wb):
        wb["Cover"].print_area = "A1:P30"
    _, _, out = fill(entries=[custom("Code", "C2", "x", "Page 2")], data=template(areas))
    pdf, engine = R.render_pdf_sheets(out, ["Cover", "Page 2"])
    assert engine == ("libreoffice" if libreoffice else "builtin")
    assert len(pypdfium2.PdfDocument(pdf)) == 2


# ── saved configuration ─────────────────────────────────────────────────────────────────────────────────────────
@pytest.fixture()
def client(db):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.deps import get_current_user, get_db
    from app.routers import coversheet_template
    app = FastAPI()
    app.include_router(coversheet_template.router, prefix="/api")
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=3, username="alice")
    app.dependency_overrides[get_db] = lambda: db
    return TestClient(app)


def save(client, data, config, project="10P900", workflow="template", name="cover.xlsx"):
    return client.post("/api/coversheet/template/config", files={"file": (name, data)},
                       data={"data": json.dumps({"project_id": project, "workflow": workflow, "config": config})})


def load(client, data, project="10P900", workflow="template", name="cover.xlsx"):
    r = client.post("/api/coversheet/template/config/load", files={"file": (name, data)},
                    data={"project_id": project, "workflow": workflow})
    assert r.status_code == 200, r.text
    return r.json()["config"]


def test_a_saved_configuration_is_restored_for_the_same_project_and_template(client):
    data = template()
    config = {"sheet": "Cover", "fields": mapping(), "custom": [custom("Project Name", "B8", "P")], "values": {"revision": "01"}}
    assert save(client, data, config).status_code == 200
    got = load(client, data)
    assert got["match"] == "file" and got["updated_by"] == "alice"
    assert {k: got[k] for k in config} == config
    config["custom"][0]["value"] = "P2"                                   # saving again updates, it does not add a second one
    save(client, data, config)
    assert load(client, data)["custom"][0]["value"] == "P2"
    assert load(client, data, project="OTHER") is None and load(client, data, workflow="builder") is None


def test_a_changed_template_of_the_same_name_is_reported_as_a_name_match(client):
    save(client, template(), {"sheet": "Cover", "fields": {}, "custom": []})
    changed = template(lambda wb: wb["Cover"].__setitem__("Z1", "changed"))
    assert load(client, changed)["match"] == "name"
    assert load(client, changed, name="another.xlsx") is None


def test_configurations_without_custom_mappings_and_bad_input(client):
    assert save(client, template(), {"sheet": "Cover", "fields": {}}).status_code == 200
    assert load(client, template())["custom"] == []
    assert save(client, template(), {"custom": "no"}).status_code == 400
    assert save(client, template(), {}, project="").status_code == 400
    assert save(client, template(), {}, workflow="x").status_code == 400
