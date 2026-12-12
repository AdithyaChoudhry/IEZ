"""The cover sheet put into a generator's workbook keeps its drawn shapes, page header / footer, rules, drop-downs and sizes."""
import datetime as dt
import io
import json
import posixpath
import re
import sys
import zipfile
from pathlib import Path
from types import SimpleNamespace
from xml.etree import ElementTree as ET

import openpyxl
import pytest
from openpyxl.formatting.rule import CellIsRule
from openpyxl.styles import PatternFill
from openpyxl.worksheet.datavalidation import DataValidation
from openpyxl.drawing.image import Image as XLImage

sys.path.insert(0, str(Path(__file__).resolve().parent))

import app.models.deliverable_cover  # noqa: E402,F401  (register the tables before the test database is made)
import app.models.mdl  # noqa: E402,F401
from utils.deliverable_output import insert_cover, prepare_for_print  # noqa: E402
from utils.io_list_print import prepare_cover  # noqa: E402

SHAPE = ('<xdr:twoCellAnchor xmlns:xdr="http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing" '
         'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"><xdr:from><xdr:col>0</xdr:col><xdr:colOff>0</xdr:colOff>'
         '<xdr:row>9</xdr:row><xdr:rowOff>0</xdr:rowOff></xdr:from><xdr:to><xdr:col>2</xdr:col><xdr:colOff>0</xdr:colOff><xdr:row>11</xdr:row>'
         '<xdr:rowOff>0</xdr:rowOff></xdr:to><xdr:sp><xdr:nvSpPr><xdr:cNvPr id="90" name="TextBox"/><xdr:cNvSpPr txBox="1"/></xdr:nvSpPr>'
         '<xdr:spPr><a:prstGeom prst="rect"><a:avLst/></a:prstGeom></xdr:spPr><xdr:txBody><a:bodyPr/><a:p><a:r><a:t>{text}</a:t></a:r></a:p>'
         '</xdr:txBody></xdr:sp><xdr:clientData/></xdr:twoCellAnchor>')


def png(colour=(200, 30, 30)) -> io.BytesIO:
    from PIL import Image
    b = io.BytesIO()
    Image.new("RGB", (40, 20), colour).save(b, "PNG")
    b.seek(0)
    return b


def with_shape(data: bytes, text: str) -> bytes:
    """A drawn text box added to every drawing of the workbook, stored the way Excel stores it."""
    src, out = zipfile.ZipFile(io.BytesIO(data)), io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        for name in src.namelist():
            part = src.read(name)
            if re.match(r"xl/drawings/drawing\d+\.xml$", name):
                part = re.sub(r"(</(?:xdr:)?wsDr>)", SHAPE.format(text=text) + r"\1", part.decode()).encode()
            z.writestr(name, part)
    return out.getvalue()


def rich_cover(title="Coversheet", text="DRAWN TEXT BOX", rules_elsewhere=False, picture=True) -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = title
    for row, (label, value) in enumerate((("Doc. No.:", "OLD"), ("Title:", "OLD"), ("Revision:", "A"), ("Date:", dt.datetime(2020, 1, 1)),
                                          ("Prepared By:", "x"), ("Checked By:", "x"), ("Approved By:", "x")), 2):
        ws.cell(row, 2, label)
        ws.cell(row, 3, value)
    ws["C5"].number_format = "dd-mmm-yy"
    ws["A20"] = "end"
    ws.merge_cells("C3:F3")
    ws.column_dimensions["C"].width = 30
    ws.column_dimensions["H"].width = 22
    ws.column_dimensions["H"].min, ws.column_dimensions["H"].max = 8, 11          # one width for H..K
    ws.sheet_format.defaultRowHeight, ws.sheet_format.defaultColWidth = 18.5, 11
    ws.oddHeader.center.text = "PAGE HEADER TEXT"
    ws.oddFooter.right.text = "PAGE FOOTER TEXT"
    ws.conditional_formatting.add("C4", CellIsRule(operator="equal", formula=['"A"'], fill=PatternFill("solid", bgColor="FF00FF00")))
    choices = DataValidation(type="list", formula1='"R0,R1"')
    ws.add_data_validation(choices)
    choices.add("C4")
    if rules_elsewhere:
        wb.create_sheet("Lists")["A1"] = "x"
        other = DataValidation(type="list", formula1="Lists!$A$1:$A$3")
        ws.add_data_validation(other)
        other.add("C6")
        ws.conditional_formatting.add("C7", CellIsRule(operator="equal", formula=["Lists!$A$1"], fill=PatternFill("solid", bgColor="FFFF0000")))
    if picture:
        ws.add_image(XLImage(png()), "E2")
    b = io.BytesIO()
    wb.save(b)
    return with_shape(b.getvalue(), text) if picture else b.getvalue()


def data_workbook(shape_text=None) -> bytes:
    wb = openpyxl.Workbook()
    wb.active.title = "Data"
    wb.active["A1"] = "x"
    if shape_text:
        wb.active.add_image(XLImage(png((20, 200, 20))), "C3")
    b = io.BytesIO()
    wb.save(b)
    return with_shape(b.getvalue(), shape_text) if shape_text else b.getvalue()


def shapes_of(data: bytes, sheet: str) -> str:
    from utils.workbook_assembly import _sheet_drawings
    z = zipfile.ZipFile(io.BytesIO(data))
    part = _sheet_drawings(z).get(sheet)
    return " ".join(re.findall(r"<a:t>([^<]*)</a:t>", z.read(part).decode())) if part else ""


def assert_sound(data: bytes) -> None:
    """No part twice, every relationship leads to a part, and the workbook opens."""
    z = zipfile.ZipFile(io.BytesIO(data))
    names = z.namelist()
    assert len(names) == len(set(names)), [n for n in names if names.count(n) > 1]
    for rels in (n for n in names if n.endswith(".rels")):
        base = posixpath.dirname(posixpath.dirname(rels))
        for r in ET.fromstring(z.read(rels)):
            if r.get("TargetMode") != "External":
                target = r.get("Target")
                path = target.lstrip("/") if target.startswith("/") else posixpath.normpath(posixpath.join(base, target))
                assert path in names, (rels, target)
    openpyxl.load_workbook(io.BytesIO(data))


def check_cover(data: bytes, sheet: str) -> None:
    assert_sound(data)
    ws = openpyxl.load_workbook(io.BytesIO(data))[sheet]
    assert "DRAWN TEXT BOX" in shapes_of(data, sheet)
    assert ws.oddHeader.center.text == "PAGE HEADER TEXT" and ws.oddFooter.right.text == "PAGE FOOTER TEXT"
    assert [str(b.sqref) for b in ws.conditional_formatting] == ["C4"] and all(b.rules for b in ws.conditional_formatting)
    assert [(v.formula1, str(v.sqref)) for v in ws.data_validations.dataValidation] == [('"R0,R1"', "C4")]
    assert len(ws._images) == 1


def test_the_inserted_cover_keeps_everything():
    out, title = insert_cover(data_workbook(), rich_cover())
    assert title == "COVER SHEET"
    check_cover(out, title)
    ws = openpyxl.load_workbook(io.BytesIO(out))[title]
    wide = [d for d in ws.column_dimensions.values() if d.width == 22]
    assert [(d.min, d.max) for d in wide] == [(8, 11)] and ws.column_dimensions["C"].width == 30
    assert (ws.sheet_format.defaultRowHeight, ws.sheet_format.defaultColWidth) == (18.5, 11)
    fill = next(iter(ws.conditional_formatting)).rules[0].dxf.fill
    assert fill.bgColor.rgb == "FF00FF00"


def test_shapes_of_the_engineering_sheets_and_of_the_cover_both_survive():
    out, title = insert_cover(data_workbook("LOOP WIRE BOX"), rich_cover())
    assert "LOOP WIRE BOX" in shapes_of(out, "Data") and "DRAWN TEXT BOX" in shapes_of(out, title)
    assert_sound(out)


def test_a_cover_sheet_already_in_the_workbook_is_replaced_at_its_place():
    wb = openpyxl.load_workbook(io.BytesIO(data_workbook()))
    wb.create_sheet("COVERSHEET", 0)["A1"] = "the template's own cover"
    b = io.BytesIO()
    wb.save(b)
    out, title = insert_cover(b.getvalue(), rich_cover("Front"))
    assert title == "COVERSHEET" and openpyxl.load_workbook(io.BytesIO(out)).sheetnames == ["COVERSHEET", "Data"]
    check_cover(out, title)


def test_a_cover_of_shapes_without_pictures_and_without_header():
    plain = openpyxl.Workbook()
    plain.active["A1"] = "cover"
    b = io.BytesIO()
    plain.save(b)
    out, title = insert_cover(data_workbook(), b.getvalue())
    assert_sound(out)
    assert shapes_of(out, title) == ""


def test_rules_that_point_at_another_sheet_are_left_out_so_the_file_stays_valid():
    out, title = insert_cover(data_workbook(), rich_cover(rules_elsewhere=True))
    check_cover(out, title)


def test_the_io_list_copy_of_the_cover_and_the_pdf_copy_keep_them_too():
    check_cover(prepare_cover(rich_cover()), "Coversheet")
    out, title = insert_cover(data_workbook(), prepare_cover(rich_cover()))
    check_cover(out, title)
    printed = prepare_for_print(out)
    assert "DRAWN TEXT BOX" in shapes_of(printed, title)
    assert openpyxl.load_workbook(io.BytesIO(printed))[title].oddFooter.right.text == "PAGE FOOTER TEXT"


def test_the_standard_iez_cover_keeps_its_column_widths_and_page_number_footer():
    from test_io_list_standard import cover
    source = cover()
    out, title = insert_cover(data_workbook(), source)
    assert_sound(out)
    a = openpyxl.load_workbook(io.BytesIO(source)).worksheets[0]
    b = openpyxl.load_workbook(io.BytesIO(out))[title]
    widths = lambda ws: sorted((d.min, d.max, d.width) for d in ws.column_dimensions.values())
    assert widths(a) == widths(b)
    assert b.oddFooter.center.text == a.oddFooter.center.text == "&P"


def test_the_standard_io_list_keeps_them_after_its_page_counting_save():
    from test_io_list_standard import COLS, df_of, fake_renderer, fixture_rows
    from utils.io_list_builder import build_io_list_document
    own = rich_cover()
    out, _name, err, _report = build_io_list_document(df_of(fixture_rows()), COLS, None, "WITH_SUMMARY", own,
                                                      renderer=fake_renderer({"IO List": 3}))
    assert err is None, err
    assert_sound(out)
    wb = openpyxl.load_workbook(io.BytesIO(out))
    ws = wb[wb.sheetnames[0]]
    assert "DRAWN TEXT BOX" in shapes_of(out, ws.title)
    assert ws.oddHeader.center.text == "PAGE HEADER TEXT" and ws.oddFooter.right.text == "PAGE FOOTER TEXT"


# ── through a generator, with the engineer's own cover template ─────────────────────────────────────────────────
@pytest.fixture()
def client(engine, db, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from sqlalchemy.orm import sessionmaker
    import app.database as database
    from app.deps import get_current_user, get_db
    from app.routers import coversheet_mdl, deliverables, instrument_list
    from test_mdl import make_mdl
    monkeypatch.setattr(database, "SessionLocal", sessionmaker(bind=engine))
    monkeypatch.setattr(deliverables, "SessionLocal", sessionmaker(bind=engine))
    app = FastAPI()
    for r in (coversheet_mdl.router, deliverables.router, instrument_list.router):
        app.include_router(r, prefix="/api")
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=21, username="alice", email="a@x")
    app.dependency_overrides[get_db] = lambda: db
    c = TestClient(app)
    mdl = make_mdl([(1, "Instrumentation", "PC286-10P195-J0001-101", "Instrument List for New WWTP", "A", "")])
    assert c.post("/api/projects/PRJ-9/coversheet/mdl/upload", files={"file": ("MDL.xlsx", mdl)},
                  data={"confirm_replace": "true"}).status_code == 200
    body = {"project_id": "PRJ-9", "doc_type": "instrument_list", "project_info": {"client": "DEMO"},
            "revisions": [{"rev_no": "01", "date": "2026-12-01", "description": "Issued", "prepared_by": "AB",
                           "checked_by": "CD", "approved_by": "EF"}]}
    assert c.put("/api/deliverables/cover", json=body).status_code == 200
    return c


def test_a_generated_instrument_list_carries_the_custom_cover_complete(client):
    wb = openpyxl.Workbook()
    wb.active.title = "IODB"
    wb.active.append(["TAG NO", "SIGNAL I/O TYPE"])
    wb.active.append(["FIT-1", "AI"])
    iodb = io.BytesIO()
    wb.save(iodb)
    r = client.post("/api/instrument-list/generate",
                    files={"iodb_file": ("I.xlsx", iodb.getvalue()), "cover_template_file": ("cover.xlsx", rich_cover())},
                    data={"selected_columns": json.dumps(["TAG NO", "SIGNAL I/O TYPE"]), "filters": "{}", "project_id": "PRJ-9"})
    assert r.status_code == 200, r.text
    assert r.json()["cover"]["applied"], r.json()["cover"]
    out = client.get("/api/instrument-list/download").content
    name = openpyxl.load_workbook(io.BytesIO(out)).sheetnames[0]
    assert_sound(out)
    ws = openpyxl.load_workbook(io.BytesIO(out))[name]
    assert "DRAWN TEXT BOX" in shapes_of(out, name)
    assert ws.oddHeader.center.text == "PAGE HEADER TEXT" and ws.oddFooter.right.text == "PAGE FOOTER TEXT"
    assert ws["C2"].value == "PC286-10P195-J0001-101" and ws["C4"].value == "01"
