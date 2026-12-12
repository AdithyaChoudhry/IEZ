"""Instrument List / I/O List: the Missing Data Review, the optional TBA filling and the width of the description columns."""
import io
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import openpyxl
import pandas as pd
import pytest
from openpyxl.utils import get_column_letter

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_io_list_standard import fake_renderer  # noqa: E402
from utils.generators import generate_instrument_list, generate_io_list  # noqa: E402
from utils.list_missing import blank_mask, fill_tba, missing_review  # noqa: E402

COLS = ["TAG NO", "EQUIPMENT DESCRIPTION", "SIGNAL DESCRIPTION", "SIGNAL I/O TYPE", "P&ID NO.", "PROCESS RANGE", "HART", "REMARKS"]
ROWS = [  # TAG, EQUIPMENT, SIGNAL, IO, P&ID, RANGE, HART, REMARKS, LOOP, AREA
    ["FIT-101", None, "FLOW", "AI", None, "0-100", False, "N/A", 101, "A"],
    ["PIT-102", "PRESSURE TRANSMITTER", "PRESSURE", "AI", "D-101", None, True, "TBA", 102, "A"],
    ["MOV-104", "   ", "OPEN FEEDBACK", "DI", None, 0, False, "-", 104, "A"],
    ["MOV-104", None, "CLOSE FEEDBACK", "DI", "D-104", "NA", None, "0", 104, "A"],
    ["MOV-104", "INLET VALVE", "OPEN COMMAND", None, "D-104", 5, True, None, 104, "A"],
    [None, "SPARE PUMP", "RUN", "DI", "D-105", 1, True, "ok", 105, "A"],
    ["LT-900", None, None, "AI", None, None, None, None, 900, "B"],        # excluded by the AREA filter
]
HEADERS = COLS + ["LOOP NUMBER", "AREA"]
FILTERS = {"AREA": ["A"]}
# blank cells of the filtered rows: output row (list sheet row - 2) -> columns
EXPECTED = {"EQUIPMENT DESCRIPTION": [0, 2, 3], "SIGNAL I/O TYPE": [4], "P&ID NO.": [0, 2], "PROCESS RANGE": [1], "HART": [3],
            "REMARKS": [4], "TAG NO": [5]}


def frame(rows=ROWS) -> pd.DataFrame:
    return pd.DataFrame(rows, columns=HEADERS)


def iodb(rows=ROWS) -> bytes:
    b = io.BytesIO()
    frame(rows).to_excel(b, sheet_name="IODB", index=False)
    return b.getvalue()


def cells(data: bytes, sheet: str) -> list:
    ws = openpyxl.load_workbook(io.BytesIO(data))[sheet]
    return [[c.value for c in row] for row in ws.iter_rows()]


def blanks_of(review: dict) -> dict:
    return {c["name"]: [review["records"][i]["row"] - 2 for i in c["records"]] for c in review["columns"]}


def test_what_counts_as_blank():
    blank = pd.Series([None, np.nan, pd.NA, pd.NaT, "", "   ", "\n"], dtype=object)
    value = pd.Series([0, "0", False, "N/A", "NA", "-", "TBA", 0.0], dtype=object)
    assert blank_mask(blank).all() and not blank_mask(value).any()


def test_review_reports_each_blank_cell_of_the_filtered_output_only():
    review, err = missing_review(frame(), COLS, FILTERS)
    assert err is None and blanks_of(review) == EXPECTED
    assert (review["total_records"], review["total_blank_cells"], review["records_with_blanks"]) == (6, 10, 6)
    assert [c["name"] for c in review["columns"]] == [c for c in COLS if c in EXPECTED]
    mov = [r for r in review["records"] if r["tag"] == "MOV-104"]
    assert [r["signal"] for r in mov] == ["OPEN FEEDBACK", "CLOSE FEEDBACK", "OPEN COMMAND"] and mov[0]["loop"] == "104"
    assert review["records"][-1] == {"row": 7, "tag": "", "loop": "105", "signal": "RUN", "io": "DI"}


def test_unselected_columns_are_not_reviewed():
    review, _ = missing_review(frame(), ["TAG NO", "HART"], FILTERS)
    assert blanks_of(review) == {"HART": [3], "TAG NO": [5]}


def test_no_blank_cells():
    review, _ = missing_review(frame(), ["SIGNAL DESCRIPTION"], FILTERS)
    assert review["total_blank_cells"] == 0 and review["columns"] == [] and review["records"] == []


def test_na_text_of_the_iodb_is_printed_and_never_counted_or_overwritten(client):
    r = post(client, "/api/instrument-list/generate", tba_columns=json.dumps(COLS))
    assert r.status_code == 200, r.text
    rows = cells(client.get("/api/instrument-list/download").content, "Sheet1")
    assert rows[1][COLS.index("REMARKS")] == "N/A" and rows[4][COLS.index("PROCESS RANGE")] == "NA"


def test_fill_tba_fills_blank_cells_of_the_chosen_columns_only_and_never_changes_the_input():
    table = frame()[COLS].iloc[:6]
    before = table.copy(deep=True)
    out, filled, err = fill_tba(table, ["EQUIPMENT DESCRIPTION", "PROCESS RANGE", "HART"], COLS)
    assert err is None and filled == 3 + 1 + 1
    pd.testing.assert_frame_equal(table, before)
    assert out["EQUIPMENT DESCRIPTION"].tolist()[:4] == ["TBA", "PRESSURE TRANSMITTER", "TBA", "TBA"]
    assert out["PROCESS RANGE"].tolist()[:4] == ["0-100", "TBA", 0, "NA"] and out["HART"].tolist()[0] is False
    assert out["P&ID NO."].isna().sum() == table["P&ID NO."].isna().sum()


def test_a_column_outside_the_output_is_refused():
    assert "AREA" in fill_tba(frame()[COLS], ["AREA"], COLS)[2]
    assert "not in the output" in generate_instrument_list(frame(), COLS, tba_columns=["AREA"])[2]


@pytest.mark.parametrize("kind", ["instrument", "io"])
def test_the_workbook_differs_from_the_plain_one_in_exactly_the_reviewed_cells(kind):
    make = generate_instrument_list if kind == "instrument" else generate_io_list
    plain = cells(make(frame(), COLS, filters=FILTERS)[0], "Sheet1")
    chosen = ["EQUIPMENT DESCRIPTION", "P&ID NO.", "TAG NO"]
    report: dict = {}
    filled = cells(make(frame(), COLS, filters=FILTERS, tba_columns=chosen, layout_report=report)[0], "Sheet1")
    review, _ = missing_review(frame(), COLS, FILTERS)
    want = {(row + 1, COLS.index(c)) for c in chosen for row in blanks_of(review)[c]}
    got = {(r, c) for r in range(len(plain)) for c in range(len(COLS)) if plain[r][c] != filled[r][c]}
    assert got == want and report["tba_cells"] == len(want) and all(filled[r][c] == "TBA" for r, c in want)
    assert len(filled) == len(plain) == review["total_records"] + 1


def test_summary_counts_ignore_an_inserted_tba():
    plain = generate_io_list(frame(), COLS, filters=FILTERS, output_mode="WITH_SUMMARY")[0]
    filled = generate_io_list(frame(), COLS, filters=FILTERS, output_mode="WITH_SUMMARY", tba_columns=COLS)[0]
    assert cells(plain, "IO Summary") == cells(filled, "IO Summary")


def test_the_equipment_description_column_is_wide_wherever_it_stands():
    long = "RAW EFFLUENT TRANSFER PUMP DISCHARGE HEADER FLOW MEASUREMENT UPSTREAM OF THE TERTIARY BLOCK"
    many = [f"COLUMN {i}" for i in range(30)]
    df = pd.DataFrame({**{c: ["SOME TEXT VALUE OF A COLUMN"] * 4 for c in many}, "EQUIPMENT DESCRIPTION": [long] * 4})
    for order in (["EQUIPMENT DESCRIPTION", *many], [*many, "EQUIPMENT DESCRIPTION"]):
        ws = openpyxl.load_workbook(io.BytesIO(generate_instrument_list(df, order)[0]))["Sheet1"]
        at = order.index("EQUIPMENT DESCRIPTION") + 1
        assert ws.column_dimensions[get_column_letter(at)].width >= 45
        assert ws.row_dimensions[2].height >= 2 * 14 * 1.31          # the long text has room to wrap


# ── API ─────────────────────────────────────────────────────────────────────────────────────────────────────────
@pytest.fixture()
def client(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.deps import get_current_user
    from app.routers import instrument_list, io_list
    monkeypatch.setattr(io_list, "render_sections", lambda wb, sheets=None, lock=None: fake_renderer({"IO List": 1})(wb, sheets))
    app = FastAPI()
    app.include_router(io_list.router, prefix="/api")
    app.include_router(instrument_list.router, prefix="/api")
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=11, username="alice")
    return TestClient(app)


def post(client, url, **data):
    return client.post(url, files={"iodb_file": ("I.xlsx", iodb())},
                       data={"selected_columns": json.dumps(COLS), "filters": json.dumps(FILTERS), **data})


@pytest.mark.parametrize("module,sheet", [("instrument-list", "Sheet1"), ("io-list", "IO List")])
def test_review_then_generate(client, module, sheet):
    r = post(client, f"/api/{module}/missing")
    assert r.status_code == 200, r.text
    review = r.json()
    assert blanks_of(review) == EXPECTED

    r = post(client, f"/api/{module}/generate", tba_columns=json.dumps(["EQUIPMENT DESCRIPTION", "SIGNAL I/O TYPE"]))
    assert r.status_code == 200, r.text
    assert r.json()["tba_cells"] == 4
    rows = cells(client.get(f"/api/{module}/download").content, sheet)
    at = rows[0].index
    assert [rows[i][at("EQUIPMENT DESCRIPTION")] for i in range(1, 5)] == ["TBA", "PRESSURE TRANSMITTER", "TBA", "TBA"]
    assert rows[5][at("SIGNAL I/O TYPE")] == "TBA"
    assert rows[1][at("P&ID NO.")] is None and rows[5][at("REMARKS")] is None          # not selected: stays blank

    r = post(client, f"/api/{module}/generate")                                       # without TBA, generation is as before
    assert r.status_code == 200 and r.json()["tba_cells"] == 0
    rows = cells(client.get(f"/api/{module}/download").content, sheet)
    assert rows[1][rows[0].index("EQUIPMENT DESCRIPTION")] is None


def test_io_basis_and_summary_are_the_same_with_tba(client):
    a = post(client, "/api/io-list/generate", output_mode="WITH_SUMMARY")
    sa = client.get("/api/io-list/download").content
    b = post(client, "/api/io-list/generate", output_mode="WITH_SUMMARY", tba_columns=json.dumps(COLS))
    sb = client.get("/api/io-list/download").content
    assert a.status_code == b.status_code == 200
    assert a.json()["basis"]["classes"] == b.json()["basis"]["classes"] and a.json()["basis"]["summary"] == b.json()["basis"]["summary"]
    for name in ("IO_BASIS", "IO Summary", "ABBREVIATION"):
        assert cells(sa, name) == cells(sb, name)


def test_uploaded_template_path_fills_tba(client):
    t = io.BytesIO()
    openpyxl.Workbook().save(t)
    r = client.post("/api/io-list/generate", files={"iodb_file": ("I.xlsx", iodb()), "template_file": ("T.xlsx", t.getvalue())},
                    data={"selected_columns": json.dumps(COLS), "filters": json.dumps(FILTERS), "tba_columns": '["HART"]'})
    assert r.status_code == 200, r.text
    assert r.json()["tba_cells"] == 1


@pytest.mark.parametrize("module", ["instrument-list", "io-list"])
def test_bad_requests(client, module):
    assert post(client, f"/api/{module}/generate", tba_columns='["AREA"]').status_code == 400
    assert post(client, f"/api/{module}/generate", tba_columns='{"a": 1}').status_code == 400
    assert post(client, f"/api/{module}/missing", filters="[]").status_code == 400
    assert post(client, f"/api/{module}/missing", selected_columns='["NOPE"]').status_code == 400


def test_registry_regeneration_keeps_the_tba_choice():
    from app.services.document_registry import _run_generator
    out, _, err, _ = _run_generator("instrument_list", iodb(), None,
                                    {"selected_columns": COLS, "filters": FILTERS, "tba_columns": ["HART"]})
    assert err is None and cells(out, "Sheet1")[4][COLS.index("HART")] == "TBA"
