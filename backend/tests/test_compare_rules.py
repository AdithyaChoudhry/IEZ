"""Dynamic rules that compare columns with columns or values (rule type COMPARE) - utils/dynamic_rules.py and its API."""
import io
import sys
from pathlib import Path
from types import SimpleNamespace

import openpyxl
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from utils import dynamic_rules as D  # noqa: E402


def cond(column, operator, value="", compare_to="column"):
    return {"column": column, "operator": operator, "value": value, "compare_to": compare_to, "logical_operator": "AND"}


def rule(conditions, **kw):
    return D.DynamicRule(name="r", rule_type="COMPARE", conditions=conditions, error_message="Mismatch", **kw)


def flagged(df, r) -> list:
    return [df["TAG NO"].iloc[e["row"] - 2] for e in D.run_dynamic_rules(df, [r], tag_col="TAG NO") if e["row"] > 1]


DF = pd.DataFrame({
    "TAG NO": ["A", "B", "C", "D", "E"],
    "SIGNAL I/O TYPE": ["AI", "AI", "DI", "AI", "AI"],
    "CALIBRATION\nUNIT": ["m3/h", "mm", "x", None, "M3/H "],
    "INST RANGE UNIT": ["m3/h", "m", "y", None, "m3/h"],
    "LOW": [2, "5", 9, "TBA", "abc"],
    "HIGH": [4, "4", 1, 7, 8],
    "LINE": ["10-SW", "20-FW", "SW", "", "30-SW"],
})


def test_two_columns_must_be_equal_ignoring_case_spaces_and_line_breaks_in_headings():
    r = rule([cond("calibration unit", "==", "INST RANGE UNIT")])
    assert flagged(DF, r) == ["B", "C"]                                     # D: both blank - nothing to compare
    found = D.run_dynamic_rules(DF, [r], tag_col="TAG NO")[0]
    assert found["column"] == "CALIBRATION\nUNIT" and found["cell"] == "C3"
    assert found["message"] == "Mismatch [CALIBRATION UNIT = 'mm', expected: equals INST RANGE UNIT = 'm']"
    assert found["rule_type"] == "COMPARE" and found["source"] == "dynamic"


def test_numbers_are_compared_and_text_is_reported_not_passed():
    r = rule([cond("LOW", "<", "HIGH")])
    assert flagged(DF, r) == ["B", "C", "E"]                                # D is TBA: skipped
    assert "'abc' is not a number" in D.run_dynamic_rules(DF, [r], tag_col="TAG NO")[-1]["message"]
    thousands = pd.DataFrame({"TAG NO": ["A", "B"], "X": ["1,000", "999.50"], "Y": [1000, 999.5]})
    assert flagged(thousands, rule([cond("X", "==", "Y")])) == [] and flagged(thousands, rule([cond("X", "<=", "Y")])) == []


def test_only_the_filtered_rows_are_checked():
    checks = [cond("CALIBRATION UNIT", "==", "INST RANGE UNIT")]
    r = rule(checks, when=[cond("SIGNAL I/O TYPE", "==", "ai", "value")])
    assert flagged(DF, r) == ["B"]
    either = rule(checks, when=[cond("SIGNAL I/O TYPE", "==", "DI", "value"), cond("TAG NO", "==", "B", "value")], when_match="any")
    assert flagged(DF, either) == ["B", "C"]
    both = rule(checks, when=[cond("SIGNAL I/O TYPE", "==", "DI", "value"), cond("TAG NO", "==", "B", "value")])
    assert flagged(DF, both) == []


def test_three_columns_with_all_or_any():
    two = [cond("CALIBRATION UNIT", "==", "INST RANGE UNIT"), cond("LOW", "<", "HIGH")]
    assert flagged(DF, rule(two)) == ["B", "C", "E"]
    assert flagged(DF, rule(two, match="any")) == ["B", "C"]               # one comparison holding is enough


@pytest.mark.parametrize("operator,value,expected", [
    ("contains", "SW", ["B", "D"]), ("!contains", "SW", ["A", "C", "E"]), ("in", "10-SW, SW", ["B", "D", "E"]), ("!empty", "", ["D"]),
    ("empty", "", ["A", "B", "C", "E"]), ("!=", "SW", ["C"]),
])
def test_comparisons_with_a_typed_value(operator, value, expected):
    assert flagged(DF, rule([cond("LINE", operator, value, "value")])) == expected


def test_a_column_the_iodb_does_not_have_is_reported_once():
    found = D.run_dynamic_rules(DF, [rule([cond("CALIBRATION UNIT", "==", "NO SUCH COLUMN")])], tag_col="TAG NO")
    assert len(found) == 1 and found[0]["row"] == 1 and "NO SUCH COLUMN" in found[0]["message"] and "not checked" in found[0]["message"]


def test_older_rules_load_and_behave_as_before():
    old = D.DynamicRule.from_dict({"name": "d", "rule_type": "DUPLICATE", "conditions": [{"column": "TAG NO", "operator": "==", "value": ""}]})
    assert old.when == [] and old.match == "all" and D.run_dynamic_rules(DF, [old]) == []


# ───────── API and validation run ─────────
@pytest.fixture()
def api(monkeypatch, tmp_path):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.deps import get_current_user
    from app.routers import validator
    monkeypatch.setattr(D, "RULES_FILE", tmp_path / "rules.json")
    app = FastAPI()
    app.include_router(validator.router, prefix="/api")
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=1, username="u")
    return TestClient(app)


def body(**kw):
    return {"name": "Units", "rule_type": "COMPARE", "error_message": "Units differ", "conditions": [cond("CALIBRATION UNIT", "==", "INST RANGE UNIT")],
            "when": [cond("SIGNAL I/O TYPE", "==", "AI", "value")], **kw}


def test_api_saves_lists_and_updates_a_comparison_rule(api):
    r = api.post("/api/validator/rules", json=body())
    assert r.status_code == 201, r.text
    rid = r.json()["id"]
    got = api.get("/api/validator/rules").json()[0]
    assert got["rule_type"] == "COMPARE" and got["conditions"][0]["compare_to"] == "column" and got["when"][0]["column"] == "SIGNAL I/O TYPE"
    r = api.put(f"/api/validator/rules/{rid}", json=body(when=[], match="any"))
    assert r.status_code == 200 and r.json()["when"] == [] and r.json()["match"] == "any"
    saved = D.load_rules()[0]
    assert flagged(DF, saved) == ["B", "C"]


@pytest.mark.parametrize("bad,why", [
    ({"conditions": []}, "at least one"), ({"conditions": [cond("", "==", "X")]}, "needs a column"),
    ({"conditions": [cond("LOW", "<", "")]}, "Choose the column"), ({"conditions": [cond("LOW", "<", "", "value")]}, "Enter the value"),
    ({"conditions": [cond("LOW", "in", "HIGH")]}, "typed values"), ({"conditions": [cond("LOW", "~", "HIGH")]}, "not a comparison"),
])
def test_api_refuses_an_incomplete_comparison_rule(api, bad, why):
    r = api.post("/api/validator/rules", json=body(**bad))
    assert r.status_code == 400 and why in r.json()["detail"] and D.load_rules() == []


def test_the_validation_run_reports_the_comparison_rule():
    from utils.generators import generate_iodb_validation
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(list(DF.columns))
    for row in DF.itertuples(index=False):
        ws.append(list(row))
    b = io.BytesIO()
    wb.save(b)
    _log, highlighted, _tba, errors, err = generate_iodb_validation(
        DF.copy(), openpyxl.load_workbook(io.BytesIO(b.getvalue())), dynamic_rules=[rule([cond("CALIBRATION UNIT", "==", "INST RANGE UNIT")])],
        validate_empty_cells=False)
    assert err is None
    mine = [e for e in errors if e.get("source") == "dynamic"]
    assert [e["cell"] for e in mine] == ["C3", "C4"]
    assert openpyxl.load_workbook(io.BytesIO(highlighted)).active["C3"].fill.fill_type == "solid"
