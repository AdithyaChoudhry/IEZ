"""IODB Format R4 (60 columns): every generator reads the new headings; earlier IODBs behave as before."""
import io

import openpyxl
import pandas as pd
import pytest

from test_cable_schedule_extra import iodb_rows, template  # synthetic instruments (conftest puts the repo on sys.path)
from utils.iodb_headers import area_class_column, is_r4, isnis_column
from utils.template_processor import process_cable_schedule, process_iodb_validation

R4 = [
    "S.NO", "REV NUMBER", "STATUS", "AREA", "SCOPE OF SUPPLY", "PREV TAG", "TAG NO", "LOOP NUMBER", "P&ID NO.", "LOCATION",
    "SIGNAL DESCRIPTION", "INSTRUMENT TYPE NAME", "INSTRUMENT MEASURING TYPE", "LOOP TYPE", "SERVICE",
    "LINE NUMBER / EQUIPMENT DESCRIPTION", "SYSTEM", "SUB SYSTEM", "SIGNAL I/O TYPE", "AREA CLASSIFICATION", "POWER SUPPLY",
    "2 WIRE / 4 WIRE", "FIELD POWER LOAD", "LOOP POWER INDICATOR", "FO/FC", "SOE", "IRP", "PROCESS RANGE", "PROCESS RANGE UNIT",
    "CALIBRATION RANGE", "CALIBRATION UNIT", "INST RANGE", "INST RANGE UNIT", "SET POINT FOR ALARM LOW LOW",
    "SET POINT FOR ALARM LOW", "SET POINT FOR ALARM HIGH", "SET POINT FOR ALARM HIGH HIGH", "ALARM UOM", "PREV JUNCTION BOX",
    "JUNCTION BOX TAG NO.", "JB TERMINAL (+)", "JB TERMINAL (-)", "PAIR DETAILS – PAIR 1", "PAIR DETAILS – PAIR 2",
    "INSTRUMENT TO JB CABLE TAG NO.", "INSTRUMENT TO JB CABLE TYPE", "BRANCH CABLE LENGTH", "MAIN CABLE TAG NUMBER",
    "MAIN CABLE TYPE", "MAIN CABLE LENGTH (MTRS)", "INSTRUMENT SIDE GLAND SIZE", "INSTRUMENT SIDE GLAND QTY",
    "JB SIDE GLAND SIZE", "JB SIDE GLAND QTY", "PANEL END GLAND SIZE", "PANEL END GLAND QTY", "HART", "SIL", "REDUNDANT I/O",
    "REMARKS",
]
# the same value under the earlier and the R4 heading
RENAMED = {"EQUIPMENT DESCRIPTION": "LINE NUMBER / EQUIPMENT DESCRIPTION", "MAIN CABLE LENGTH(MTRS)": "MAIN CABLE LENGTH (MTRS)",
           "IS/NIS TYPE": "AREA CLASSIFICATION"}


def book(rows, columns) -> bytes:
    buf = io.BytesIO()
    pd.DataFrame(rows, columns=columns).to_excel(buf, sheet_name="IODB", index=False)
    return buf.getvalue()


def pair(with_lcp=True):
    """(earlier-format IODB, R4 IODB) holding the same instruments, junction box terminals included."""
    rows = iodb_rows(with_lcp)
    for i, r in enumerate(rows, 1):
        r["S.NO"] = i
        r.pop("TERMINAL STRIP NO.", None), r.pop("TERMINAL NO. SIGNAL", None)           # R4 has no such columns
    old = [c for c in rows[0] if not c.startswith("TERMINAL")]
    old_rows = [dict(r, **{"JB TERMINAL +": f"{i}A", "JB TERMINAL -": f"{i}B"}) for i, r in enumerate(rows, 1)]
    new_rows = [dict({RENAMED.get(k, k): v for k, v in r.items()}, **{"JB TERMINAL (+)": f"{i}A", "JB TERMINAL (-)": f"{i}B",
                     "PREV TAG": "OLD-1", "PREV JUNCTION BOX": "JB-OLD"}) for i, r in enumerate(rows, 1)]
    branch = ["INSTRUMENT TO JB CABLE TYPE", "BRANCH CABLE LENGTH"]          # both formats have them
    return book(old_rows, old + ["JB TERMINAL +", "JB TERMINAL -"] + branch), book(new_rows, R4)


def cells(data: bytes):
    wb = openpyxl.load_workbook(io.BytesIO(data))
    return {(ws.title, c.coordinate): str(c.value) for ws in wb.worksheets for row in ws.iter_rows() for c in row
            if c.value not in (None, "")}


def schedule(data: bytes) -> dict:
    out, _, err = process_cable_schedule(io.BytesIO(data), io.BytesIO(template()), "JUNCTION BOX TAG NO.", "TAG NO",
                                         output_mode="WITH_SUMMARY", extra_sheets=["mcc_di", "mcc_do", "vfd", "mov", "lcp"],
                                         extra_report={})
    assert err is None
    return cells(out)


def test_cable_schedule_is_the_same_for_both_formats():
    old, new = pair()
    a, b = schedule(old), schedule(new)
    assert {k: (a.get(k), b.get(k)) for k in set(a) | set(b) if a.get(k) != b.get(k)} == {}
    assert not any("JB-OLD" in v or "OLD-1" in v for v in b.values())          # history columns are never taken for current ones


def test_shared_helpers():
    old, new = (pd.read_excel(io.BytesIO(d), sheet_name="IODB") for d in pair())
    assert is_r4(new.columns) and not is_r4(old.columns)
    assert isnis_column(old) == "IS/NIS TYPE" and isnis_column(new) == "AREA CLASSIFICATION"
    assert area_class_column(new) is None
    earlier = pd.DataFrame({"AREA CLASSIFICATION": ["SAFE AREA", "HAZARDOUS"]})
    assert isnis_column(earlier) is None and area_class_column(earlier) == "AREA CLASSIFICATION"


def findings(rows, columns=R4):
    out = process_iodb_validation(book(rows, columns), validate_empty_cells=False)
    assert out[4] is None
    return {(e["row"], e["rule_id"], e["column"]) for e in out[3]}


def r4_row(n, **kw):
    r = dict.fromkeys(R4, "-")
    r.update({"S.NO": n, "TAG NO": f"FIT-{n}", "INSTRUMENT TYPE NAME": "FLOW INDICATING TRANSMITTER", "SIGNAL I/O TYPE": "AI",
              "JUNCTION BOX TAG NO.": "AJB-1", "PREV JUNCTION BOX": None, "AREA CLASSIFICATION": "IS", "SUB SYSTEM": "-",
              "POWER SUPPLY": "24 V DC", "2 WIRE / 4 WIRE": "2 WIRE", "FO/FC": "N/A"})
    r.update(kw)
    return r


def test_validator_rules_on_r4():
    rows = [
        r4_row(1),                                                                     # clean (sheet row 2)
        r4_row(2, **{"INSTRUMENT TYPE NAME": "PRESSURE GAUGE"}),
        r4_row(3, **{"AREA CLASSIFICATION": "SAFE AREA"}),
        r4_row(4, **{"POWER SUPPLY": "230V AC"}),
        r4_row(5, **{"POWER SUPPLY": "230V AC", "2 WIRE / 4 WIRE": "4 WIRE"}),          # clean
        r4_row(6, **{"JUNCTION BOX TAG NO.": "DJB-1", "PREV JUNCTION BOX": "AJB-9"}),
        r4_row(7, **{"FO/FC": "LAST POS"}),
        r4_row(8, **{"SET POINT FOR ALARM LOW LOW": 50, "SET POINT FOR ALARM LOW": 10, "SET POINT FOR ALARM HIGH": 80,
                     "SET POINT FOR ALARM HIGH HIGH": 90}),
        r4_row(9, **{"JUNCTION BOX TAG NO.": "N/A"}),                                   # wired directly: clean
    ]
    assert findings(rows) == {
        (3, "4", "INSTRUMENT TYPE NAME"), (4, "2", "AREA CLASSIFICATION"), (5, "5", "2 WIRE / 4 WIRE"),
        (7, "6", "JUNCTION BOX TAG NO."), (8, "9", "FO/FC"), (9, "10", "SET POINT FOR ALARM LOW"),
    }


def test_previous_tag_and_junction_box_may_be_blank():
    out = process_iodb_validation(book([r4_row(1, **{"PREV TAG": "FIT-0"}), r4_row(2, **{"PREV TAG": None})], R4),
                                  validate_empty_cells=True)
    assert [e for e in out[3] if e["column"].startswith("PREV")] == []


def test_list_defaults_use_the_r4_headings():
    from utils.list_defaults import build_list_defaults

    df = pd.read_excel(io.BytesIO(pair()[1]), sheet_name="IODB")
    for kind in ("instrument_list", "io_list"):
        got = build_list_defaults(kind, df)
        assert got["missing_columns"] == []
        assert "LINE NUMBER / EQUIPMENT DESCRIPTION" in got["columns"] and "PROCESS RANGE UNIT" in got["columns"]
    assert "REDUNDANT I/O" in build_list_defaults("io_list", df)["columns"]


def test_isnis_in_summary_junction_boxes_and_loop_test():
    from utils.io_summary import build_io_summary
    from utils.junction_box_schedule import read_iodb_info
    from utils.loop_test.iodb_fields import parse_iodb

    old, new = pair()
    a, b = (build_io_summary(pd.read_excel(io.BytesIO(d), sheet_name="IODB")) for d in (old, new))
    assert b.has_isnis and b.rows == a.rows
    jb_old, jb_new = read_iodb_info(old), read_iodb_info(new)
    assert jb_new["JB-1"]["isnis"] == jb_old["JB-1"]["isnis"] == ["NIS"] and jb_new["JB-1"]["area_class"] == []
    got = parse_iodb(new).resolved
    assert got["IS_NIS"] == "AREA CLASSIFICATION" and got["FAIL_ACTION"] == "FO/FC"
    assert (got["JB_TERMINAL_PLUS"], got["JB_TERMINAL_MINUS"]) == ("JB TERMINAL (+)", "JB TERMINAL (-)")
    assert got["JB_TAG"] == "JUNCTION BOX TAG NO." and got["TAG_NO"] == "TAG NO"


def test_process_db_takes_the_line_number():
    from utils.process_db import instruments, template as process_template

    row = r4_row(1, **{"INSTRUMENT MEASURING TYPE": "ELECTROMAGNETIC TYPE", "LINE NUMBER / EQUIPMENT DESCRIPTION": "100-W-001",
                       "PREV TAG": "OLD-1"})
    found = instruments.analyze_iodb(book([row], R4), process_template.load_template()).instruments
    assert [(i.tag, i.standard["LINE NUMBER"]) for i in found] == [("FIT-1", "100-W-001")]


def test_compare_puts_r4_columns_in_a_category():
    from utils.iodb_compare.categories import category_of

    assert [h for h in R4 if h != "S.NO" and category_of(h) == "99"] == []
