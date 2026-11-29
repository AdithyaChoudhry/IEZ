"""Cable Schedule: the MCC AI-AO sheet (analog signals of an MCC), and one merged MAIN CABLE LENGTH cell per junction box main
cable on the instrument sheet. All data here is made up."""
import io
import re
import sys
from pathlib import Path

import openpyxl
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.routers.cable_schedule import DEFAULT_TEMPLATE_PATH  # noqa: E402
from utils import cable_schedule_extra as X  # noqa: E402
from utils.template_processor import process_cable_schedule  # noqa: E402

from test_cable_schedule_extra import COLS, df_of, iodb_rows, row, run, sheet  # noqa: E402,F401


def analog_rows():
    """Two MCC loops with analog signals: ML-5 has an AI and an AO without cable data, ML-6 has an AI and an AO on their own cables;
    ML-7 has only an AO."""
    return [
        row("II-ML-5", "ML-5", "AERATION BLOWER B-5", "MOTOR CURRENT", "BLOWER", "AI", sub="MCC"),
        row("SC-ML-5", "ML-5", "AERATION BLOWER B-5", "SPEED SETPOINT", "BLOWER", "AO", sub="MCC"),
        row("II-ML-6", "ML-6", "FEED PUMP P-6", "MOTOR CURRENT", "PUMP", "AI", sub="MCC", ctag="IC-MCC-AI-006", ctype="1Px1.5", clen=90),
        row("SC-ML-6", "ML-6", "FEED PUMP P-6", "SPEED SETPOINT", "PUMP", "AO", sub="MCC", ctag="IC-MCC-AO-006", ctype="1Px1.5", clen=95),
        row("SC-ML-7", "ML-7", "DOSING PUMP P-7", "STROKE SETPOINT", "PUMP", "AO", sub="MCC"),
    ]


def iodb_with_analog() -> bytes:
    df = pd.DataFrame(iodb_rows() + analog_rows(), columns=COLS)
    buf = io.BytesIO()
    df.to_excel(buf, sheet_name="IODB", index=False)
    return buf.getvalue()


# ── MCC AI-AO ──────────────────────────────────────────────────────────────────
def test_mcc_ai_and_ao_go_to_their_own_sheet_and_nowhere_else():
    parts = X.split_records(X.normalize(df_of(iodb_with_analog()))[0])
    assert [r.tag_no for r in parts["mcc_aio"]] == ["II-ML-5", "SC-ML-5", "II-ML-6", "SC-ML-6", "SC-ML-7"]
    assert {r.io for r in parts["mcc_di"]} == {"DI"} and {r.io for r in parts["mcc_do"]} == {"DO"}
    assert not {"II-ML-5", "SC-ML-7"} & {r.tag_no for k, v in parts.items() if k != "mcc_aio" for r in v}
    assert X.parse_selection("MCC AI-AO") == ["mcc_aio"]


def test_availability_says_why_when_the_iodb_has_no_mcc_analog_signal():
    from test_cable_schedule_extra import iodb
    a = X.availability(df_of(iodb()))
    assert a["mcc_aio"]["available"] is False and "AI or AO signals of an MCC" in a["mcc_aio"]["reason"]
    assert X.availability(df_of(iodb_with_analog()))["mcc_aio"]["available"] is True


def test_the_sheet_lists_each_loop_with_its_ai_and_ao_and_merges_the_loop_cell():
    out, err, rep = run(["mcc_aio", "mcc_do"], data=iodb_with_analog())
    assert err is None, err
    names = openpyxl.load_workbook(io.BytesIO(out)).sheetnames
    assert "MCC AI-AO" in names and "MCC DO" in names
    ws = sheet(out, "MCC AI-AO")
    hdr = {}
    for r in (9, 10):
        for c in range(1, ws.max_column + 1):
            v = ws.cell(r, c).value
            if isinstance(v, str) and v.strip():
                hdr.setdefault(re.sub(r"\s+", " ", v).strip().lower(), c)
    tag_c, from_c = hdr["tag no"], hdr["from"]
    rows = {ws.cell(r, tag_c).value: r for r in range(11, ws.max_row + 1) if ws.cell(r, tag_c).value}
    assert list(rows) == ["II-ML-5", "SC-ML-5", "II-ML-6", "SC-ML-6", "SC-ML-7"]
    merged = {str(m) for m in ws.merged_cells.ranges}
    col = openpyxl.utils.get_column_letter(from_c)
    # ML-5: one entry (no cable data) whose loop cell spans both signals; ML-6: two cables, the loop cell still spans both
    assert f"{col}{rows['II-ML-5']}:{col}{rows['SC-ML-5']}" in merged and ws.cell(rows["II-ML-5"], from_c).value == "ML-5"
    assert f"{col}{rows['II-ML-6']}:{col}{rows['SC-ML-6']}" in merged and ws.cell(rows["II-ML-6"], from_c).value == "ML-6"
    assert ws.cell(rows["SC-ML-7"], from_c).value == "ML-7"
    cable_c = hdr["cable no"]
    assert ws.cell(rows["II-ML-6"], cable_c).value == "IC-MCC-AI-006" and ws.cell(rows["SC-ML-6"], cable_c).value == "IC-MCC-AO-006"
    assert any(s["label"] == "MCC AI-AO" for s in rep["stats"])


def test_the_sheet_gets_the_mcc_do_header_with_its_own_title():
    from test_cable_header_v3 import VALUES
    rep = {}
    out, _fn, err = process_cable_schedule(io.BytesIO(iodb_with_analog()), io.BytesIO(Path(DEFAULT_TEMPLATE_PATH).read_bytes()),
                                           "JUNCTION BOX TAG NO.", "TAG NO", extra_sheets=X.parse_selection("MCC DO,MCC AI-AO"),
                                           extra_report=rep, header_meta=dict(VALUES))
    assert err is None, err
    wb = openpyxl.load_workbook(io.BytesIO(out))
    aio, do = wb["MCC AI-AO"], wb["MCC DO"]
    assert aio["A6"].value == "MCC AI-AO CABLE SCHEDULE" and do["A6"].value == "MCC DO CABLE SCHEDULE"
    head = lambda ws: sorted(str(m) for m in ws.merged_cells.ranges if m.max_row <= 6)
    assert head(aio) == head(do)                                            # the approved MCC DO arrangement
    assert not [w for w in rep.get("warnings", []) if "MCC AI-AO" in w and "header" in w.lower()]


# ── instrument sheet: main cable length ────────────────────────────────────────
def inst_iodb() -> bytes:
    cols = ["TAG NO", "LOOP NUMBER", "EQUIPMENT DESCRIPTION", "SIGNAL I/O TYPE", "INSTRUMENT TYPE NAME", "JUNCTION BOX TAG NO.",
            "INSTRUMENT TO JB CABLE TAG NO", "INSTRUMENT TO JB CABLE", "BRANCH CABLE LENGTH", "MAIN CABLE TAG NUMBER",
            "MAIN CABLE TYPE", "MAIN CABLE LENGTH(Mtrs)"]
    data = []
    for i in range(1, 4):                      # JB-A: one main cable, 3 instruments, length on the first row only
        data.append([f"FIT-10{i}", f"F-10{i}", "FEED", "AI", "FLOW TRANSMITTER", "JB-A", f"IC-FIT-10{i}", "1Px1.5", 40 + i,
                     "MC-JB-A", "8Px1.5", 200 if i == 1 else None])
    for i in range(1, 3):                      # JB-B: conflicting lengths - every row keeps its own value
        data.append([f"PIT-20{i}", f"P-20{i}", "FEED", "AI", "PRESSURE TRANSMITTER", "JB-B", f"IC-PIT-20{i}", "1Px1.5", 30,
                     "MC-JB-B", "4Px1.5", 150 + i])
    data.append(["LIT-301", "L-301", "TANK", "AI", "LEVEL TRANSMITTER", "JB-C", "IC-LIT-301", "1Px1.5", 25, "MC-JB-C", "4Px1.5", 90])
    buf = io.BytesIO()
    pd.DataFrame(data, columns=cols).to_excel(buf, sheet_name="IODB", index=False)
    return buf.getvalue()


@pytest.fixture(scope="module")
def inst():
    out, _fn, err = process_cable_schedule(io.BytesIO(inst_iodb()), io.BytesIO(Path(DEFAULT_TEMPLATE_PATH).read_bytes()),
                                           "JUNCTION BOX TAG NO.", "TAG NO")
    assert err is None, err
    wb = openpyxl.load_workbook(io.BytesIO(out))
    ws = next(w for w in wb.worksheets if any("MAIN CABLE LENGTH" in str(c.value or "").upper() for r in w.iter_rows(max_row=12) for c in r))
    hr = next(r for r in range(1, 15) if any("MAIN CABLE LENGTH" in str(ws.cell(r, c).value or "").upper() for c in range(1, ws.max_column + 1)))
    col = lambda word: next(c for c in range(1, ws.max_column + 1) if word in str(ws.cell(hr, c).value or "").upper())
    tags = {ws.cell(r, col("TAG NUMBER")).value: r for r in range(hr + 1, ws.max_row + 1)
            if str(ws.cell(r, col("TAG NUMBER")).value or "").startswith(("FIT", "PIT", "LIT"))}
    return ws, col("MAIN CABLE LENGTH"), tags


def test_one_merged_length_cell_per_junction_box_main_cable(inst):
    ws, lc, tags = inst
    L = openpyxl.utils.get_column_letter(lc)
    merged = {str(m) for m in ws.merged_cells.ranges if m.min_col == m.max_col == lc}
    last_fit = max(tags[t] for t in tags if t.startswith("FIT"))
    span = f"{L}{tags['FIT-101']}:{L}{last_fit + 2}"
    assert span in merged and str(ws.cell(tags["FIT-101"], lc).value) == "200"
    assert not any(m != span and int(re.findall(r"\d+", m)[0]) in range(tags["FIT-101"], last_fit + 3) for m in merged)


def test_a_conflicting_or_single_cable_keeps_its_own_cells(inst):
    ws, lc, tags = inst
    assert str(ws.cell(tags["PIT-201"], lc).value) == "151" and str(ws.cell(tags["PIT-202"], lc).value) == "152"
    L = openpyxl.utils.get_column_letter(lc)
    merged = {str(m) for m in ws.merged_cells.ranges if m.min_col == m.max_col == lc}
    assert f"{L}{tags['PIT-201']}:{L}{tags['PIT-202'] + 2}" not in merged
    assert str(ws.cell(tags["LIT-301"], lc).value) == "90"
