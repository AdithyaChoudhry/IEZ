"""Visual Cell Mapping: the layout sent to the browser matches the workbook, and reading it changes nothing."""
import io
from types import SimpleNamespace

import openpyxl
import pytest
from openpyxl.styles import Border, Side

from utils.coversheet_mapping_view import template_view
from utils.coversheet_render import sheet_model


def template() -> bytes:
    wb = openpyxl.Workbook()
    wb.active.title = "Notes"
    wb.active["A1"] = "instructions"
    ws = wb.create_sheet("CLIENT COVER")
    ws.column_dimensions["B"].width = 30
    ws.column_dimensions["C"].hidden = True
    ws.row_dimensions[12].height = 40
    ws.merge_cells("B12:H14")
    ws["B11"] = "DOCUMENT TITLE"
    ws["B16"] = "Document No."
    ws["C26"] = "=1+1"
    thin = Side(style="thin")
    ws["B16"].border = Border(left=thin, right=thin, top=thin, bottom=thin)
    b = io.BytesIO()
    wb.save(b)
    return b.getvalue()


def test_view_gives_real_coordinates_merges_texts_and_formulas():
    data = template()
    v = template_view(data, "CLIENT COVER")
    assert v["sheets"] == ["Notes", "CLIENT COVER"] and v["sheet"] == "CLIENT COVER"
    assert [12, 2, 14, 8] in v["merges"]
    assert v["texts"]["B16"] == "Document No." and v["formulas"] == ["C26"]
    m = v["model"]
    assert len(m["xs"]) == v["cols"] + 1 and len(m["ys"]) == v["rows"] + 1             # one edge per column / row, from A1
    assert m["xs"][2] - m["xs"][1] == pytest.approx(30 * 7 + 5)                        # column B at its own width
    assert m["xs"][3] == m["xs"][2]                                                    # column C is hidden
    assert m["ys"][12] - m["ys"][11] == pytest.approx(40 * 96 / 72)
    assert v["rows"] >= 26 and v["cols"] >= 8
    assert template_view(data)["sheet"] == "CLIENT COVER"                              # the cover sheet is picked by itself
    assert data == template() or openpyxl.load_workbook(io.BytesIO(data))["CLIENT COVER"]["B16"].value == "Document No."


def test_preview_range_of_the_generated_cover_is_unchanged():
    data = template()
    ws = openpyxl.load_workbook(io.BytesIO(data))["CLIENT COVER"]
    printed = sheet_model(data, "CLIENT COVER")                                        # no bounds: as before this feature
    assert len(printed["ys"]) - 1 == ws.max_row


def test_fingerprint_changes_when_the_layout_changes():
    data = template()
    wb = openpyxl.load_workbook(io.BytesIO(data))
    wb["CLIENT COVER"].merge_cells("B20:D20")
    b = io.BytesIO()
    wb.save(b)
    assert template_view(data, "CLIENT COVER")["fingerprint"] != template_view(b.getvalue(), "CLIENT COVER")["fingerprint"]


@pytest.fixture()
def client():
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.deps import get_current_user
    from app.routers import coversheet_template as R
    app = FastAPI()
    app.include_router(R.router, prefix="/api")
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=3, username="u")
    return TestClient(app)


def test_api(client):
    r = client.post("/api/coversheet/template/view", files={"file": ("c.xlsx", template())}, data={"sheet": "CLIENT COVER"})
    assert r.status_code == 200 and r.json()["sheet"] == "CLIENT COVER"
    assert client.post("/api/coversheet/template/view", files={"file": ("c.xlsm", template())}).status_code == 200
    assert client.post("/api/coversheet/template/view", files={"file": ("c.pdf", b"%PDF")}).status_code == 400
    assert client.post("/api/coversheet/template/view", files={"file": ("c.xlsx", b"junk")}).status_code == 400
    assert client.post("/api/coversheet/template/view", files={"file": ("c.xlsx", template())}, data={"sheet": "nope"}).status_code == 422
    p = client.post("/api/coversheet/template/view/printed", files={"file": ("c.xlsx", template())}, data={"sheet": "CLIENT COVER"})
    assert p.status_code == 200 and p.json()["pages"]
