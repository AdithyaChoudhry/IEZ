"""Fixes found with the GAIL files: "-" is not a shared terminal, IODB values are not written into columns of another unit, and
the level transmitter requisitions ask for every process value their datasheet has. All data here is made up."""
import io
import sys
from pathlib import Path

import openpyxl
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "backend"), str(ROOT)]

from utils import datasheet_library as DL  # noqa: E402
from utils import datasheet_process as PD  # noqa: E402
from utils import sop_consolidated as SC  # noqa: E402
from utils.loop_engine.source import SourceRow  # noqa: E402
from utils.process_db.template import load_template  # noqa: E402


# ── 1. loop wiring ─────────────────────────────────────────────────────────────
def duplicates(**second):
    from utils.loop_engine.analysis import LoopResult, _terminal_checks
    base = {"MARSH_CAB": "PANEL-1", "TS_STRIP": "X1", "SPD_TAG": "-", "SPD_POS": "-", "FSPD_TAG": "-", "RLY_TAG": "-", "IE_BAR": "-",
            "IE_TERM": "-", "JB_TAG": "-", "JB_TB": "-", "JB_T1": "-", "JB_T2": "-", "FIELD_CABLE": "-", "DEV_TB": "-", "DEV_T1": "-", "DEV_T2": "-"}
    rows = {"L1": [SourceRow(2, {**base, "TAG": "A-1", "TS_T1": "1", "TS_T2": "2"})],
            "L2": [SourceRow(3, {**base, "TAG": "A-2", "TS_T1": "3", "TS_T2": "4", **second})]}
    loops = [LoopResult(n, [r[0].row]) for n, r in rows.items()]
    _terminal_checks(loops, rows)
    return [i.to_dict() for L in loops for i in L.issues]


def test_dash_and_na_cells_are_never_a_shared_or_repeated_terminal():
    assert duplicates() == []
    assert duplicates(SPD_TAG="NA", SPD_POS="N/A", RLY_TAG="--") == []


@pytest.mark.parametrize("second", [{"TS_T1": "1"}, {"SPD_TAG": "SPD-9", "SPD_POS": "1"}, {"RLY_TAG": "R-1"}])
def test_real_shared_terminals_are_still_reported(second):
    extra = dict(second)
    from utils.loop_engine.analysis import LoopResult, _terminal_checks
    base = {"MARSH_CAB": "PANEL-1", "TS_STRIP": "X1", "TS_T1": "1", "TS_T2": "2", **{k: v for k, v in extra.items() if k != "TS_T1"}}
    rows = {"L1": [SourceRow(2, {**base, "TAG": "A-1"})], "L2": [SourceRow(3, {**base, "TAG": "A-2", "TS_T1": "3" if "TS_T1" not in extra else "1", "TS_T2": "4"})]}
    loops = [LoopResult(n, [r[0].row]) for n, r in rows.items()]
    _terminal_checks(loops, rows)
    assert any(i.to_dict()["code"] == "DUPLICATE PHYSICAL TERMINATION" for L in loops for i in L.issues)


# ── 5. IODB units on the datasheet ─────────────────────────────────────────────
@pytest.mark.parametrize("column,header,unit,clash", [
    ("INST RANGE", "INSTRUMENT RANGE (mm)", "mtrs", True), ("CALIBRATION RANGE", "CALIBRATION RANGE (mm)", "mtrs", True),
    ("CALIBRATION RANGE", "CALIBRATION RANGE (mm)", "mm", False), ("INST RANGE", "INSTRUMENT RANGE (Mtrs)", "m", False),
    ("CALIBRATION RANGE", "CALIBRATED RANGE (Kg/cm2 g)", "kg/cm2", False), ("CALIBRATION RANGE", "CALIBRATED RANGE (Kg/cm2 g)", "bar", True),
    ("CALIBRATION RANGE", "CALIBRATION RANGE (mm)", "TBA", False), ("CALIBRATION RANGE", "CALIBRATION RANGE (mm)", "-", False),
    ("CALIBRATION RANGE", "CALIBRATION RANGE", "mtrs", False), ("SERVICE", "SERVICE (mm)", "mtrs", False),
])
def test_unit_comparison(column, header, unit, clash):
    unit_column = {"INST RANGE": "INST RANGE UNIT"}.get(column, "CALIBRATION UNIT")
    row = pd.Series({column: "0-50", unit_column: unit})
    assert (PD.iodb_unit_clash(row, column, header) is not None) is clash


def level_iodb(unit):
    wb = openpyxl.Workbook(); ws = wb.active; ws.title = "IODB"
    ws.append(["TAG NO", "INSTRUMENT TYPE", "SIGNAL I/O TYPE", "CALIBRATION RANGE", "CALIBRATION UNIT", "INST RANGE", "INST RANGE UNIT"])
    for i in (1, 2):
        ws.append([f"LT-{i}", "LEVEL TRANSMITTER - NCR", "AI", "0-4500", "mm", "0-5", unit])
    b = io.BytesIO(); wb.save(b); return b.getvalue()


def annexure_column(validation, word):
    col = next(c for c in validation["annexure"]["columns"] if word in c["label"].upper())
    return [r[str(col["col"])] for r in validation["annexure"]["preview"]], col["label"]


def test_a_metre_value_is_not_written_into_a_millimetre_column_and_is_reported():
    args = ("lt_radar", level_iodb("mtrs"), ["LT-1", "LT-2"], {}, None, "LEVEL TRANSMITTER - NCR")
    res = DL.validate(*args)
    values, label = annexure_column(res, "INSTRUMENT RANGE")
    assert values == [None, None] and annexure_column(res, "CALIBRATION RANGE")[0] == ["0-4500", "0-4500"]
    said = [i["message"] for i in res["issues"] if i["code"] == "IODB_UNIT_MISMATCH"]
    assert len(said) == 1 and "0-5 mtrs" in said[0] and "in mm" in said[0] and "LT-1" in said[0]
    assert not any(i["code"] == "MISSING_TAG_DATA" and i.get("field") == label for i in res["issues"])
    assert {m["label"] for m in res["annexure"]["missing"]} >= {label}                    # it can still be typed
    out = DL.generate("lt_radar", args[1], args[2], {}, None, {}, instrument_type=args[5])[0]
    cells = [c.value for row in openpyxl.load_workbook(io.BytesIO(out))["ANNEXURE-I"].iter_rows() for c in row]
    assert "0-5" not in cells and "0-4500" in cells


def test_a_matching_unit_is_copied_and_a_process_db_value_silences_the_report():
    res = DL.validate("lt_radar", level_iodb("mm"), ["LT-1", "LT-2"], {}, None, "LEVEL TRANSMITTER - NCR")
    assert annexure_column(res, "INSTRUMENT RANGE")[0] == ["0-5", "0-5"] and not any(i["code"] == "IODB_UNIT_MISMATCH" for i in res["issues"])


# ── 4. level transmitter requisitions ──────────────────────────────────────────
@pytest.mark.parametrize("key", ["lt_radar", "lt_gwr", "lt_ultrasonic", "lt_dp_open"])
def test_level_requisitions_ask_for_every_process_value_of_their_datasheet(key):
    t = load_template()
    wb = openpyxl.Workbook(); wb.active.append(["TAG NO", "INSTRUMENT TYPE"]); wb.active.append(["X", "Y"]); b = io.BytesIO(); wb.save(b)
    lc = DL.load_context(key, b.getvalue())
    need = set()
    for c in lc.ctx.annexure.columns:
        rule = PD.rule_for(c.header, c.sub)[0] if c.kind == "data" else None
        if rule:
            need |= {rule.heading, rule.high} - {""}
    assert need <= set(t.profiles[key].fields), need - set(t.profiles[key].fields)
    assert not any(key in w for w in t.warnings)                                        # the declared field count agrees with the mapping
