"""IO_BASIS signal preview: the actual signals of each class, loop by loop, without touching the classification or the workbook."""
from utils.io_list_basis import build_basis, signal_preview

from test_io_list_standard import M1, df_of, fixture_rows, loops, rec


def by_key(rows):
    res = build_basis(df_of(rows))
    return {r["key"]: r for r in res.review_rows(with_preview=True)}


def shown(row, loop=None):
    p = row["preview"]
    index = dict(p["loops"])[loop] if loop else p["loops"][0][1]
    return p["sets"][index]


def test_every_class_has_its_own_signals_and_identical_loops_are_listed_once():
    rows = by_key(fixture_rows())
    for r in rows.values():
        assert r["preview"]["loops"] and len(r["preview"]["compositions"]) == 1, r["key"]
    m1 = rows["motor|TYPE-M1"]["preview"]
    assert len(m1["loops"]) == 5 and len(m1["sets"]) == 1                      # 5 loops, one list - not 35 rows
    assert shown(rows["motor|TYPE-M1"])["signals"] == [list(s) for s in M1]
    assert ["AO", "SPEED CONTROL"] in shown(rows["motor|TYPE-M2"])["signals"]
    assert [s[0] for s in shown(rows["valve|TYPE-1"])["signals"]] == ["DI", "DI", "DO", "DO"]
    # instrument classes all show TYPE "-": each is found by its own key and keeps the IODB wording (not "... Feedback")
    inst = {k: r for k, r in rows.items() if r["category"] == "instrument"}
    assert len(inst) == 3 and all(r["type"] == "-" for r in inst.values())
    assert shown(inst["instrument|PRESSURE TRANSMITTER"])["signals"] == [["AI", "PRESSURE"]]
    assert shown(inst["instrument|LEVEL SWITCH"])["signals"] == [["DI", "LEVEL"]]


def test_different_compositions_stay_apart_and_match_the_configurations():
    short = M1[:4]
    rows = loops("MS", 3, "TYPE-M1", M1, "PUMP") + loops("MS", 1, "TYPE-M1", short, "PUMP", start=10)
    r = by_key(rows)["motor|TYPE-M1"]
    assert r["preview"]["compositions"] == [3, 1] == [c["count"] for c in r["configs"]]
    assert shown(r, "MS-001")["composition"] == 0 and len(shown(r, "MS-001")["signals"]) == 7
    assert shown(r, "MS-010")["composition"] == 1 and len(shown(r, "MS-010")["signals"]) == 4      # not filled up from other loops
    assert [l for l, _ in r["preview"]["loops"]] == r["candidates"]


def test_repeated_signals_in_a_loop_are_kept():
    r = by_key(loops("MS", 2, "TYPE-M1", [("DI", "RUN"), ("DI", "RUN"), ("DO", "START")], "PUMP"))["motor|TYPE-M1"]
    assert shown(r)["signals"] == [["DI", "RUN"], ["DI", "RUN"], ["DO", "START"]]


def test_soft_unknown_and_missing_values_are_shown_apart_and_never_invented():
    rows = loops("MS", 1, "TYPE-M1", [("DI", "RUN"), ("DO", "-"), ("SOFT", "HOURS"), ("-", "LOCAL GAUGE"), ("XYZ", ""), ("MODBUS", "SPEED")], "PUMP")
    s = shown(by_key(rows)["motor|TYPE-M1"])
    assert s["signals"] == [["DI", "RUN"], ["DO", ""]]                        # missing description stays empty
    assert s["others"] == [["SOFT", "HOURS"], ["", "LOCAL GAUGE"], ["XYZ", ""], ["MODBUS", "SPEED"]]


def test_instruments_without_a_loop_number_are_listed_by_tag():
    rows = [rec("PIT-1", "", "", "AI", "PRESSURE A", "PRESSURE TRANSMITTER"), rec("", "", "", "AI", "PRESSURE B", "PRESSURE TRANSMITTER")]
    p = by_key(rows)["instrument|PRESSURE TRANSMITTER"]["preview"]
    assert [l for l, _ in p["loops"]] == ["Tag PIT-1", "Record 2 (no loop or tag)"]


def test_preview_is_extra_data_only():
    res = build_basis(df_of(fixture_rows()))
    plain = res.review_rows()
    assert all("preview" not in r for r in plain)
    full = res.review_rows(with_preview=True)
    assert [{k: v for k, v in r.items() if k != "preview"} for r in full] == plain
    assert res.review_rows() == plain                                           # asking for it changes nothing
    assert signal_preview([]) == {"loops": [], "sets": [], "compositions": []}


def test_only_the_rows_given_to_the_analysis_are_previewed():
    rows = fixture_rows()
    kept = [r for r in rows if r["LOOP NUMBER"] != "MS-005"]                  # what a status / column filter would leave
    assert [l for l, _ in by_key(kept)["motor|TYPE-M1"]["preview"]["loops"]] == ["MS-001", "MS-002", "MS-003", "MS-004"]
