"""
Process Data Management (/api/process-db): eligible instruments, requisitions from the Standard Process DB template, the project's
Master Process DB, consolidation of completed files and IODB revisions. All IODBs and all process values here are synthetic.
"""
import io
import json
import zipfile
from types import SimpleNamespace
from xml.etree import ElementTree as ET

import openpyxl
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.auth.models import Base
from app.deps import get_current_user, get_db
from app.models.document_registry import Project
from app.models.process_db import ProcessBatch, ProcessHistory, ProcessInstrument, ProcessMaster, ProcessValue
from app.routers import process_db as R
from app.services import process_db as S
from utils.process_db import consolidate as C
from utils.process_db import workbook as W
from utils.process_db.instruments import analyze_iodb, classify, type_listing
from utils.process_db.template import TemplateError, load_template, parse_template

T = load_template()
B = "/api/process-db"
EM = "FLOW TRANSMITTER - ELECTROMAGNETIC"
NCR = "LEVEL TRANSMITTER - NON CONTACT RADAR"
PT = "PRESSURE TRANSMITTER"
COLS = ["REV NO", "STATUS", "AREA CLASSIFICATION", "TAG NO", "DESCRIPTION", "P&ID NO", "INSTRUMENT TYPE", "SERVICE",
        "EQUIPMENT NO", "EQUIPMENT DESCRIPTION", "LINE NO", "LINE SIZE", "SIGNAL I/O TYPE", "LOOP NO"]


def row(tag, kind, io="AI", status="NEW", service="RAW WATER", loop="", rev=0, line="L-1"):
    return [rev, status, "SAFE", tag, f"{kind} {tag}", "PID-001", kind, service, "T-101", "TANK", line, "100", io, loop]


BASE = [
    row("10-FIT-001", EM), row("20-FIT-001", EM, service="OTHER AREA"),
    row("FI-001", EM, "SOFT"), row("FAH-001", EM, "soft"),
    row("LIT-001", NCR), row("LIT-002", NCR),
    row("PIT-001", PT), row("PIT-001", PT),                                  # the same transmitter on two rows
    row("PIT-009", PT, status="DELETED"), row("PAH-009", PT, "SOFT", status="DELETED"),
    row("PIT-007", PT, ""),                                                  # a transmitter without an I/O type
    row("PG-001", "PRESSURE GAUGE - BOURDON", "-"), row("FI-100", "FLOW INDICATOR - GLASS", ""),
    row("PSH-001", "PRESSURE SWITCH", "DI"),
    row("XV-001", "CONTROL VALVE", "AO", loop="101"),
    row("FV-002", "CONTROL VALVE", "AO", loop="102"), row("FZT-002", "CONTROL VALVE", "AI", loop="102"),
    row("RT-001", "TORQUE TRANSMITTER"), row("-", PT),
]
ELIGIBLE = ["10-FIT-001", "20-FIT-001", "LIT-001", "LIT-002", "PIT-001", "PG-001", "FI-100", "PSH-001", "XV-001", "RT-001"]


def iodb(rows=BASE, cols=COLS) -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "IODB"
    ws.append(cols)
    for r in rows:
        ws.append(r)
    b = io.BytesIO()
    wb.save(b)
    return b.getvalue()


def sheet(data: bytes):
    wb = openpyxl.load_workbook(io.BytesIO(data))
    ws = wb["PROCESS_DB"]
    head = {ws.cell(3, c).value: c for c in range(1, ws.max_column + 1)}
    return wb, ws, head


def rows_by_tag(data: bytes) -> dict:
    _, ws, head = sheet(data)
    return {ws.cell(r, head["TAG NUMBER"]).value: {h: ws.cell(r, c).value for h, c in head.items()} for r in range(4, ws.max_row + 1)}


def fill(data: bytes, values: dict) -> bytes:
    """values {tag: {heading: value}} typed into a generated requisition, as the Process Engineering team would."""
    wb, ws, head = sheet(data)
    at = {ws.cell(r, head["TAG NUMBER"]).value: r for r in range(4, ws.max_row + 1)}
    for tag, per in values.items():
        for h, v in per.items():
            ws.cell(at[tag], head[h]).value = v
    b = io.BytesIO()
    wb.save(b)
    return b.getvalue()


def plain(headings, rows, sheet_name="PROCESS_DB") -> bytes:
    """A hand-made completed file: one heading row and the given rows."""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = sheet_name
    ws.append(headings)
    for r in rows:
        ws.append(r)
    b = io.BytesIO()
    wb.save(b)
    return b.getvalue()


@pytest.fixture()
def env(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'pdb.db'}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, autoflush=False)
    with Session() as db:
        db.add_all([Project(project_id="P1", name="P1"), Project(project_id="P2", name="P2")])
        db.commit()
    who = {"name": "engineer1"}

    def database():
        s = Session()
        try:
            yield s
        finally:
            s.close()

    app = FastAPI()
    app.include_router(R.router, prefix="/api")
    app.dependency_overrides[get_db] = database
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=1, username=who["name"])
    client = TestClient(app)

    class Env:
        c, S, user, url = client, Session, who, str(engine.url)

        def sync(self, data=None, pid="P1", name="IODB_R0.xlsx"):
            data = data or iodb()
            files = {"iodb_file": (name, data)}
            p = client.post(f"{B}/projects/{pid}/sync/preview", files=files)
            assert p.status_code == 200, p.text
            p = p.json()
            r = client.post(f"{B}/projects/{pid}/sync", files=files, data={"base_version": p["base_version"], "iodb_sha256": p["iodb_sha256"]})
            assert r.status_code == 200, r.text
            return r.json()

        def requisition(self, selection, data=None, pid="P1", expect=200):
            r = client.post(f"{B}/requisition", files={"iodb_file": ("IODB.xlsx", data or iodb())},
                            data={"selection": json.dumps({"acknowledge_provisional": True, **selection}), "project_id": pid})
            assert r.status_code == expect, r.text
            return r.content if expect == 200 else r.json()["detail"]

        def preview(self, files, pid="P1", expect=200):
            r = client.post(f"{B}/projects/{pid}/consolidate/preview", files=[("files", (n, d)) for n, d in files])
            assert r.status_code == expect, r.text
            return r.json()

        def apply(self, preview, decisions=None, pid="P1", expect=200):
            r = client.post(f"{B}/projects/{pid}/consolidate/{preview['batch_id']}/apply", data={"decisions": json.dumps(decisions or {})})
            assert r.status_code == expect, r.text
            return r.json()

        def consolidate(self, files, pid="P1"):
            return self.apply(self.preview(files, pid), pid=pid)

        def master(self, pid="P1") -> dict:
            r = client.get(f"{B}/projects/{pid}/master/download")
            assert r.status_code == 200, r.text
            return rows_by_tag(r.content)

        def version(self, pid="P1"):
            return client.get(f"{B}/projects/{pid}/status").json().get("version")

    return Env()


def item(preview, tag, field):
    return next(i for i in preview["items"] if i["tag"] == tag and i["field"] == field)


# ───────── eligible physical instruments ─────────
def test_only_eligible_physical_instruments_are_listed_and_every_record_is_counted_once():
    a = analyze_iodb(iodb(), T)
    assert [x.tag for x in a.instruments] == ELIGIBLE
    s = a.summary
    parts = ("deleted_records", "soft_records", "without_tag", "other_equipment_records", "not_applicable_records",
             "valve_review_records", "duplicate_records", "eligible_instruments")
    assert sum(s[k] for k in parts) == s["raw_records"] == len(BASE)
    assert (s["deleted_records"], s["soft_records"], s["duplicate_records"], s["valve_review_records"]) == (2, 2, 1, 2)
    assert a.excluded[C.tag_key("FI-001")] == "SOFT signal" and a.excluded[C.tag_key("PIT-009")] == "DELETED in the IODB"
    assert C.tag_key("PIT-007") in a.excluded
    assert any("FV-002" in r["tag"] and "identity not established" in r["issue"] for r in a.review)


def test_standard_columns_come_from_the_iodb_and_missing_ones_stay_blank():
    x = analyze_iodb(iodb(), T).instruments[0]
    assert x.standard["TAG NUMBER"] == "10-FIT-001" and x.standard["SERVICE"] == "RAW WATER" and x.standard["REV NUMBER"] == "0"
    assert x.standard["LINE SIZE"] == "100" and x.standard["INSTRUMENT MEASURING TYPE"] == ""


def test_unknown_status_is_reported_not_treated_as_deleted():
    a = analyze_iodb(iodb([row("PIT-1", PT, status="ON HOLD?")]), T)
    assert a.summary["eligible_instruments"] == 1 and any("ON HOLD?" in r["issue"] for r in a.review)


# ───────── instrument profiles and the template ─────────
@pytest.mark.parametrize("label,name,measuring", [
    (EM, "Flow Transmitter", "Electromagnetic"), (NCR, "Level Transmitter", "Non-Contact Radar"),
    ("LEVEL TRANSMITTER - GUIDED WAVE RADAR", "Level Transmitter", "Guided Wave Radar"), (PT, "Pressure Transmitter", ""),
    ("DIFFERENTIAL PRESSURE TRANSMITTER", "Differential Pressure Transmitter", ""),
    ("FLOW TRANSMITTER ULTRASONIC CLAMP ON", "Flow Transmitter", "Ultrasonic Clamp On"), ("LEVEL GAUGE MAGNETIC", "Level Gauge", "Magnetic"),
    ("TEMPERATURE GAUGE", "Temperature Gauge", ""), ("PRESSURE GUAGE - DIAPHRAGM", "Pressure Gauge", "Diaphragm"),
    ("PH ANALYSER", "Analytical Instrument", "pH"), ("CONTROL VALVE", "Control Valve", "")])
def test_each_type_wording_resolves_to_its_template_profile(label, name, measuring):
    from utils.process_db.instruments import match_profile
    key, why = match_profile(label, T)
    assert key and not why, why
    assert (T.profiles[key].name.casefold(), T.profiles[key].measuring.casefold()) == (name.casefold(), measuring.casefold())


@pytest.mark.parametrize("label", ["LEVEL TRANSMITTER - RADAR", "LEVEL TRANSMITTER - DP", "FLOW TRANSMITTER - ULTRASONIC",
                                   "PRESSURE GAUGE", "TORQUE TRANSMITTER", "LEVEL SWITCH", "VALVE POSITIONER"])
def test_ambiguous_or_unsupported_wording_gets_no_profile(label):
    wanted, why = classify(label)
    assert wanted is None and why


def test_template_columns_profiles_and_status():
    assert len(T.standard) == 14 and T.standard[4] == "TAG NUMBER" and len(T.headings) == len(set(T.headings))
    for p in T.profiles.values():
        assert p.fields == T.ordered(p.fields) and not set(p.fields) & set(T.standard)
    assert T.profiles["pt"].provisional and not T.profiles["ft_em"].provisional
    for uom, fields in C.UNIT_GROUPS.items():
        assert T.heading(uom) and all(T.heading(f) for f in fields), uom
    listing = type_listing(analyze_iodb(iodb(), T), T)
    assert {p["key"]: p["count"] for p in listing["profiles"]}["ft_em"] == 2
    assert listing["unsupported"][0]["type"] == "TORQUE TRANSMITTER"


@pytest.mark.parametrize("damage", ["sheet", "reference"])
def test_an_invalid_template_is_refused(damage):
    wb = openpyxl.load_workbook(io.BytesIO(T.data))
    if damage == "sheet":
        del wb["INSTRUMENT_COLUMN_MAPPING"]
    else:
        ws = wb["INSTRUMENT_COLUMN_MAPPING"]
        cell = next(c for r in ws.iter_rows() for c in r if c.value == "FLOW MAX")
        cell.value = "FLOW MAXIMUM (RENAMED)"
    b = io.BytesIO()
    wb.save(b)
    with pytest.raises(TemplateError):
        parse_template(b.getvalue(), "broken.xlsx")


# ───────── requisitions ─────────
def test_requisition_holds_one_sheet_with_the_mapped_columns_in_master_order(env):
    data = env.requisition({"profiles": ["ft_em"]})
    wb, ws, head = sheet(data)
    assert wb.sheetnames == ["PROCESS_DB"]
    columns = [ws.cell(3, c).value for c in range(1, ws.max_column + 1)]
    assert columns == T.ordered([*T.standard, *T.profiles["ft_em"].fields]) and columns[:14] == T.standard
    assert ws.max_row == 5 and [ws.cell(r, head["TAG NUMBER"]).value for r in (4, 5)] == ["10-FIT-001", "20-FIT-001"]
    assert [ws.cell(r, 1).value for r in (4, 5)] == [1, 2]
    assert all(ws.cell(4, head[h]).value is None for h in T.profiles["ft_em"].fields)
    assert ws.cell(4, head["TAG NUMBER"]).protection.locked and not ws.cell(4, head["FLOW MAX"]).protection.locked
    assert ws.protection.sheet and ws.freeze_panes
    merged = sorted((m.min_row, m.min_col, m.max_col) for m in ws.merged_cells.ranges)
    for r in (1, 2):                                                          # title / group merges never overlap and stay inside
        spans = [(a, b) for row_, a, b in merged if row_ == r]
        assert all(b <= len(columns) for _, b in spans)
        assert all(x[1] < y[0] for x, y in zip(spans, spans[1:]))


def test_selected_tags_additional_columns_and_several_types(env):
    data = env.requisition({"profiles": ["ft_em"], "tags": ["20-FIT-001"], "additional": ["TANK HEIGHT (mm)"]})
    rows = rows_by_tag(data)
    assert list(rows) == ["20-FIT-001"] and "TANK HEIGHT (mm)" in rows["20-FIT-001"]
    both = env.requisition({"profiles": ["ft_em", "lt_radar"]})
    _, ws, head = sheet(both)
    assert ws.max_row == 7 and "TANK HEIGHT (mm)" in head and "FLOW MAX" in head
    assert "TANK HEIGHT (mm)" not in T.profiles["ft_em"].fields
    assert ws.cell(4, head["TANK HEIGHT (mm)"]).fill.fill_type not in (None, "solid")        # hatched: not applicable
    assert env.requisition({"profiles": ["ft_em"], "tags": ["FI-001"]}, expect=422).startswith("Not an eligible")
    assert "Not a master" in env.requisition({"profiles": ["ft_em"], "additional": ["INVENTED"]}, expect=400)
    assert "Select an instrument type" in env.requisition({}, expect=400)


def test_provisional_mappings_need_an_acknowledgement(env):
    assert "provisional" in env.requisition({"profiles": ["pt"], "acknowledge_provisional": False}, expect=400)
    env.requisition({"profiles": ["ft_em"], "acknowledge_provisional": False})


def test_select_all_has_every_column_and_every_eligible_instrument(env):
    data = env.requisition({"all": True})
    wb, ws, _ = sheet(data)
    assert wb.sheetnames == ["PROCESS_DB"]
    assert [ws.cell(3, c).value for c in range(1, ws.max_column + 1)] == T.headings
    assert list(rows_by_tag(data)) == ELIGIBLE


def test_text_that_looks_like_a_formula_stays_text(env):
    wb = openpyxl.load_workbook(io.BytesIO(iodb([row("FIT-1", EM, service="x")])))
    cell = wb["IODB"].cell(2, COLS.index("SERVICE") + 1)
    cell.value, cell.data_type = '=HYPERLINK("http://x","y")', "s"             # text in the IODB, not a formula
    b = io.BytesIO()
    wb.save(b)
    _, ws, head = sheet(env.requisition({"profiles": ["ft_em"]}, data=b.getvalue()))
    got = ws.cell(4, head["SERVICE"])
    assert got.value.startswith("=HYPERLINK") and got.data_type == "s"


# ───────── Master Process DB ─────────
def test_initialisation_is_reviewed_and_holds_the_same_instruments(env):
    assert env.c.get(f"{B}/projects/P1/status").json()["initialised"] is False
    data = iodb()
    done = env.sync(data)
    assert done["counts"]["new"] == len(ELIGIBLE) and done["version"] == 1
    assert list(env.master()) == ELIGIBLE
    st = env.c.get(f"{B}/projects/P1/status").json()
    assert st["instruments"] == len(ELIGIBLE) and st["with_data"] == 0 and st["coverage"]["unmapped"] == 1
    again = env.sync(data)
    assert again["applied"] is False and env.version() == 1


def test_projects_are_separate_and_must_exist(env):
    env.sync()
    assert env.c.get(f"{B}/projects/P2/status").json()["initialised"] is False
    assert env.c.get(f"{B}/projects/P2/master/download").status_code == 409
    assert env.c.get(f"{B}/projects/NOPE/status").status_code == 404
    env.sync(iodb([row("PIT-500", PT)]), pid="P2")
    assert list(env.master("P2")) == ["PIT-500"] and list(env.master()) == ELIGIBLE


def test_every_route_needs_a_signed_in_user():
    app = FastAPI()
    app.include_router(R.router, prefix="/api")
    c = TestClient(app)
    for method, path in (("get", "/template"), ("post", "/analyze"), ("post", "/requisition"), ("get", "/projects/P1/status"),
                         ("get", "/projects/P1/master/download"), ("post", "/projects/P1/consolidate/1/apply")):
        assert getattr(c, method)(B + path).status_code in (401, 403), path


# ───────── consolidation ─────────
def test_three_completed_files_are_consolidated_incrementally(env):
    env.sync()
    em = fill(env.requisition({"profiles": ["ft_em"]}), {"10-FIT-001": {"FLOW MAX": 250, "FLOW UOM": "m3/h", "OPERATING PRESSURE MIN": 0}})
    ncr = fill(env.requisition({"profiles": ["lt_radar"]}), {"LIT-002": {"TANK HEIGHT (mm)": 8000, "PROCESS FLUID": "Water"}})
    pv = env.preview([("EM.xlsx", em), ("NCR.xlsx", ncr)])
    assert pv["summary"]["new_values"] == 5 and pv["summary"]["matched_instruments"] == 2 and pv["summary"]["standard_discrepancies"] == 0
    assert env.master()["10-FIT-001"]["FLOW MAX"] is None                    # a preview writes nothing
    done = env.apply(pv)
    assert (done["accepted_values"], done["updated_instruments"]) == (5, 2)
    pt = fill(env.requisition({"profiles": ["pt"]}), {"PIT-001": {"OPERATING PRESSURE MAX": 10, "PRESSURE UOM": "bar"}})
    env.consolidate([("PT.xlsx", pt)])
    m = env.master()
    assert list(m) == ELIGIBLE and list(m["PIT-001"]) == T.headings
    assert (m["10-FIT-001"]["FLOW MAX"], m["10-FIT-001"]["OPERATING PRESSURE MIN"], m["10-FIT-001"]["FLOW UOM"]) == (250, 0, "m3/h")
    assert (m["LIT-002"]["TANK HEIGHT (mm)"], m["PIT-001"]["OPERATING PRESSURE MAX"]) == (8000, 10)
    assert m["20-FIT-001"]["FLOW MAX"] is None
    h = env.c.get(f"{B}/projects/P1/history", params={"tag": "10-FIT-001"}).json()["entries"]
    assert {e["field"] for e in h} >= {"FLOW MAX"} and h[0]["file"] == "EM.xlsx" and h[0]["by"] == "engineer1"


def test_blank_identical_and_changed_values(env):
    env.sync()
    base = env.requisition({"profiles": ["ft_em"]})
    env.consolidate([("a.xlsx", fill(base, {"10-FIT-001": {"FLOW MAX": 250, "FLOW MIN": 10}}))])
    # blank never erases, the same value is not a change
    pv = env.preview([("b.xlsx", fill(base, {"10-FIT-001": {"FLOW MAX": "250.0"}}))])
    assert pv["items"] == [] and pv["summary"]["identical_values"] == 1
    pv = env.preview([("c.xlsx", fill(base, {"10-FIT-001": {"FLOW MAX": 300}}))])
    it = item(pv, "10-FIT-001", "FLOW MAX")
    assert (it["kind"], it["default"], it["existing"]) == ("changed", "retain", 250)
    kept = env.apply(pv)                                                       # default: keep the existing value
    assert kept["accepted_values"] == 0 and env.version() == 2 and env.master()["10-FIT-001"]["FLOW MAX"] == 250
    pv = env.preview([("c.xlsx", fill(base, {"10-FIT-001": {"FLOW MAX": 300}}))])
    env.apply(pv, {it["id"]: 0})
    m = env.master()["10-FIT-001"]
    assert (m["FLOW MAX"], m["FLOW MIN"]) == (300, 10)


def test_conflicting_files_need_a_choice(env):
    env.sync()
    base = env.requisition({"profiles": ["ft_em"]})
    one, two = fill(base, {"10-FIT-001": {"FLOW MAX": 100}}), fill(base, {"10-FIT-001": {"FLOW MAX": 200}})
    pv = env.preview([("one.xlsx", one), ("two.xlsx", two)])
    it = item(pv, "10-FIT-001", "FLOW MAX")
    assert it["kind"] == "conflict" and it["default"] == "retain" and [o["value"] for o in it["options"]] == [100, 200]
    done = env.apply(pv)
    assert done["unresolved_conflicts"] == 1 and env.master()["10-FIT-001"]["FLOW MAX"] is None
    assert {e["action"] for e in env.c.get(f"{B}/projects/P1/history").json()["entries"]} == {"unresolved conflict"}
    pv = env.preview([("one.xlsx", one), ("two.xlsx", two)])
    env.apply(pv, {item(pv, "10-FIT-001", "FLOW MAX")["id"]: 1})
    assert env.master()["10-FIT-001"]["FLOW MAX"] == 200


def test_the_same_file_twice_adds_nothing(env):
    env.sync()
    done = fill(env.requisition({"profiles": ["ft_em"]}), {"10-FIT-001": {"FLOW MAX": 5}})
    pv = env.preview([("a.xlsx", done), ("copy.xlsx", done)])
    assert pv["files"][1]["valid"] is False and "Same content" in pv["files"][1]["error"] and len(pv["items"]) == 1
    env.apply(pv)
    again = env.preview([("a.xlsx", done)])
    assert again["items"] == [] and "consolidated before" in again["files"][0]["note"]
    with env.S() as db:
        assert db.query(ProcessValue).count() == 1


def test_unknown_deleted_and_soft_tags_never_create_rows(env):
    env.sync()
    f = plain(["TAG NUMBER", "FLOW MAX"], [["NEW-999", 1], ["PIT-009", 2], ["FI-001", 3], ["30-FIT-001", 4], ["10-FIT-001", 5]])
    pv = env.preview([("x.xlsx", f)])
    reasons = {u["tag"]: u["reason"] for u in pv["unmatched"]}
    assert reasons["PIT-009"] == "DELETED in the IODB" and reasons["FI-001"] == "SOFT signal"
    assert set(reasons) == {"NEW-999", "PIT-009", "FI-001", "30-FIT-001"}
    env.apply(pv)
    assert list(env.master()) == ELIGIBLE and env.master()["20-FIT-001"]["FLOW MAX"] is None


def test_headings_are_matched_by_name_in_any_order_and_unknown_ones_reported(env):
    env.sync()
    f = plain(["FLOW MIN", "SOMETHING ELSE", "TAG NUMBER", "FLOW MAX"], [[1, "z", "10-FIT-001", 9]])
    pv = env.preview([("x.xlsx", f)])
    assert pv["files"][0]["unknown_columns"][0]["heading"] == "SOMETHING ELSE"
    env.apply(pv)
    m = env.master()["10-FIT-001"]
    assert (m["FLOW MIN"], m["FLOW MAX"]) == (1, 9) and "SOMETHING ELSE" not in m


def test_a_standard_column_difference_never_changes_the_master(env):
    env.sync()
    f = fill(env.requisition({"profiles": ["ft_em"]}), {"10-FIT-001": {"SERVICE": "CHANGED BY UPLOAD", "FLOW MAX": 7}})
    pv = env.preview([("x.xlsx", f)])
    assert pv["discrepancies"][0]["field"] == "SERVICE" and item(pv, "10-FIT-001", "FLOW MAX")["default"] == "retain"
    env.apply(pv, {item(pv, "10-FIT-001", "FLOW MAX")["id"]: 0})
    m = env.master()["10-FIT-001"]
    assert (m["SERVICE"], m["FLOW MAX"]) == ("RAW WATER", 7)


def test_a_column_outside_the_profile_needs_review_unless_it_was_requested(env):
    env.sync()
    pv = env.preview([("x.xlsx", plain(["TAG NUMBER", "TANK HEIGHT (mm)"], [["10-FIT-001", 5]]))])
    assert pv["items"][0]["default"] == "retain" and "not mapped" in pv["items"][0]["flags"][0]
    requested = env.requisition({"profiles": ["ft_em"], "additional": ["TANK HEIGHT (mm)"]})
    pv = env.preview([("y.xlsx", fill(requested, {"10-FIT-001": {"TANK HEIGHT (mm)": 5}}))])
    assert pv["items"][0]["default"] == "accept"


def test_a_unit_change_cannot_silently_change_existing_values(env):
    env.sync()
    base = env.requisition({"profiles": ["ft_em"]})
    env.consolidate([("a.xlsx", fill(base, {"10-FIT-001": {"FLOW MAX": 250, "FLOW MIN": 10, "FLOW UOM": "m3/h"}}))])
    other = fill(base, {"10-FIT-001": {"FLOW MAX": 70, "FLOW UOM": "L/s"}})
    pv = env.preview([("b.xlsx", other)])
    uom, top = item(pv, "10-FIT-001", "FLOW UOM"), item(pv, "10-FIT-001", "FLOW MAX")
    assert uom["default"] == top["default"] == "retain" and any("unit" in f for f in top["flags"])
    for decisions in ({uom["id"]: 0}, {top["id"]: 0}, {uom["id"]: 0, top["id"]: 0}):        # FLOW MIN is still in m3/h
        assert "Nothing was consolidated" in env.apply(pv, decisions, expect=400)["detail"]
    assert env.master()["10-FIT-001"]["FLOW UOM"] == "m3/h"
    full = fill(base, {"10-FIT-001": {"FLOW MAX": 70, "FLOW MIN": 3, "FLOW UOM": "L/s"}})
    pv = env.preview([("c.xlsx", full)])
    env.apply(pv, {i["id"]: 0 for i in pv["items"]})
    m = env.master()["10-FIT-001"]
    assert (m["FLOW MAX"], m["FLOW MIN"], m["FLOW UOM"]) == (70, 3, "L/s")


def test_placeholders_are_stored_but_not_counted(env):
    env.sync()
    env.consolidate([("a.xlsx", plain(["TAG NUMBER", "FLOW MAX", "FLOW MIN"], [["10-FIT-001", "TBA", "N/A"]]))])
    r = env.c.get(f"{B}/projects/P1/master", params={"search": "10-FIT-001"}).json()["rows"][0]
    assert (r["coverage"]["filled"], r["coverage"]["placeholders"], r["coverage"]["status"]) == (1, 1, "partial")


def test_wrong_project_bad_files_and_broken_decisions_are_refused(env):
    env.sync()
    env.sync(pid="P2")
    for_p2 = fill(env.requisition({"profiles": ["ft_em"]}, pid="P2"), {"10-FIT-001": {"FLOW MAX": 1}})
    assert "generated for project 'P2'" in env.preview([("p2.xlsx", for_p2)], expect=400)["detail"]
    good = plain(["TAG NUMBER", "FLOW MAX"], [["10-FIT-001", 1]])
    pv = env.preview([("bad.xlsx", b"not excel"), ("nosheet.xlsx", plain(["TAG NUMBER"], [["A"]], "OTHER")),
                      ("notag.xlsx", plain(["FLOW MAX"], [[1]])), ("old.xls", b"x"), ("good.xlsx", good)])
    assert [f["valid"] for f in pv["files"]] == [False, False, False, False, True] and all(f["error"] for f in pv["files"][:4])
    env.apply(pv, {"999": 0}, expect=400)
    env.apply(pv, {pv["items"][0]["id"]: 5}, expect=400)
    env.apply(pv, pid="P2", expect=404)                                       # another project cannot apply it
    env.user["name"] = "engineer2"
    env.apply(pv, expect=404)                                                 # nor another user
    env.user["name"] = "engineer1"
    env.apply(pv)
    env.apply(pv, expect=409)                                                 # only once
    assert env.master("P2")["10-FIT-001"]["FLOW MAX"] is None


def test_a_stale_preview_is_refused(env):
    env.sync()
    first = env.preview([("a.xlsx", plain(["TAG NUMBER", "FLOW MAX"], [["10-FIT-001", 1]]))])
    env.user["name"] = "engineer2"
    env.consolidate([("b.xlsx", plain(["TAG NUMBER", "FLOW MAX"], [["10-FIT-001", 2]]))])
    env.user["name"] = "engineer1"
    assert "Validate the files again" in env.apply(first, expect=409)["detail"]
    assert env.master()["10-FIT-001"]["FLOW MAX"] == 2


def test_a_concurrent_version_change_writes_nothing(env):
    env.sync()
    pv = env.preview([("a.xlsx", plain(["TAG NUMBER", "FLOW MAX"], [["10-FIT-001", 1]]))])
    with env.S() as db:
        master = db.query(ProcessMaster).one()
        with pytest.raises(S.ProcessDbError):
            S._claim(db, master, master.version - 1)
    env.apply(pv)


def test_a_failure_while_writing_leaves_the_master_unchanged(env, monkeypatch):
    env.sync()
    pv = env.preview([("a.xlsx", plain(["TAG NUMBER", "FLOW MAX", "FLOW MIN"], [["10-FIT-001", 9, 1]]))])
    real, calls = S._history, []

    def failing(*args):
        calls.append(1)
        if len(calls) == 2:
            raise RuntimeError("disk full")
        return real(*args)

    monkeypatch.setattr(S, "_history", failing)
    with env.S() as db, pytest.raises(RuntimeError):
        S.apply_batch(db, "P1", pv["batch_id"], {}, T, "engineer1")
    with env.S() as db:
        assert (db.query(ProcessValue).count(), db.query(ProcessHistory).count(), db.query(ProcessMaster).one().version) == (0, 0, 1)
        assert db.get(ProcessBatch, pv["batch_id"]).status == "preview"


def test_collected_data_survives_a_restart(env):
    env.sync()
    env.consolidate([("a.xlsx", plain(["TAG NUMBER", "FLOW MAX"], [["10-FIT-001", 42]]))])
    engine = create_engine(env.url)                                           # a new process would open the same database
    with sessionmaker(bind=engine)() as db:
        data, name, count = S.export(db, "P1", T)
    assert count == len(ELIGIBLE) and name == "Process_DB_Master_P1_v2.xlsx" and rows_by_tag(data)["10-FIT-001"]["FLOW MAX"] == 42


def test_existing_values_go_into_a_new_requisition_only_when_asked(env):
    env.sync()
    env.consolidate([("a.xlsx", plain(["TAG NUMBER", "FLOW MAX"], [["10-FIT-001", 42]]))])
    assert rows_by_tag(env.requisition({"profiles": ["ft_em"]}))["10-FIT-001"]["FLOW MAX"] is None
    assert rows_by_tag(env.requisition({"profiles": ["ft_em"], "include_existing": True}))["10-FIT-001"]["FLOW MAX"] == 42
    assert env.version() == 2                                                 # generating changes nothing


# ───────── revised IODB ─────────
def test_a_revised_iodb_keeps_the_data_and_reports_every_change(env):
    env.sync()
    env.consolidate([("a.xlsx", plain(["TAG NUMBER", "FLOW MAX", "TANK HEIGHT (mm)"],
                                      [["10-FIT-001", 42, None], ["LIT-001", None, 8000], ["LIT-002", None, 9000]]))])
    revised = [r for r in BASE if r[3] not in ("10-FIT-001", "20-FIT-001", "LIT-001", "LIT-002")]
    revised += [row("10-FIT-001", EM, service="TREATED WATER", rev=1), row("20-FIT-001", EM, status="DELETED", service="OTHER AREA"),
                row("LIT-001", "LEVEL TRANSMITTER - ULTRASONIC"), row("NEW-001", PT)]
    data = iodb(revised)
    p = env.c.post(f"{B}/projects/P1/sync/preview", files={"iodb_file": ("R1.xlsx", data)}).json()
    assert p["new"] == ["NEW-001"] and {r["tag"] for r in p["removed"]} == {"20-FIT-001", "LIT-002"}
    assert next(r for r in p["removed"] if r["tag"] == "LIT-002")["has_data"] is True
    assert [c["tag"] for c in p["classification_changed"]] == ["LIT-001"]
    assert {"field": "SERVICE", "from": "RAW WATER", "to": "TREATED WATER"} in next(r for r in p["revised"] if r["tag"] == "10-FIT-001")["changes"]
    # another file than the one reviewed is refused
    r = env.c.post(f"{B}/projects/P1/sync", files={"iodb_file": ("R0.xlsx", iodb())}, data={"base_version": 2, "iodb_sha256": p["iodb_sha256"]})
    assert r.status_code == 409
    env.sync(data, name="R1.xlsx")
    m = env.master()
    assert "NEW-001" in m and "20-FIT-001" not in m and "LIT-002" not in m
    assert (m["10-FIT-001"]["SERVICE"], m["10-FIT-001"]["FLOW MAX"], m["LIT-001"]["TANK HEIGHT (mm)"]) == ("TREATED WATER", 42, 8000)
    with env.S() as db:
        gone = db.query(ProcessInstrument).filter_by(tag="LIT-002").one()
        assert gone.current is False and db.query(ProcessValue).filter_by(instrument_id=gone.id).count() == 1
    flagged = env.c.get(f"{B}/projects/P1/master", params={"search": "LIT-001"}).json()["rows"][0]
    assert "type changed" in flagged["flag"]
    env.c.post(f"{B}/projects/P1/instruments/reviewed", data={"tag": "LIT-001"})
    assert env.c.get(f"{B}/projects/P1/status").json()["flagged"] == 0
    env.sync(iodb(), name="R0.xlsx")                                          # the retired instrument returns with its data
    assert env.master()["LIT-002"]["TANK HEIGHT (mm)"] == 9000


def test_an_iodb_without_instruments_never_empties_the_master(env):
    env.sync()
    data = iodb([row("FI-001", EM, "SOFT")])
    p = env.c.post(f"{B}/projects/P1/sync/preview", files={"iodb_file": ("e.xlsx", data)}).json()
    r = env.c.post(f"{B}/projects/P1/sync", files={"iodb_file": ("e.xlsx", data)},
                   data={"base_version": p["base_version"], "iodb_sha256": p["iodb_sha256"]})
    assert r.status_code == 400 and list(env.master()) == ELIGIBLE


def test_master_view_filters_and_pages(env):
    env.sync()
    v = env.c.get(f"{B}/projects/P1/master", params={"size": 3, "page": 2}).json()
    assert (v["total"], v["pages"], [r["s_no"] for r in v["rows"]]) == (len(ELIGIBLE), 4, [4, 5, 6])
    v = env.c.get(f"{B}/projects/P1/master", params={"profile": "ft_em"}).json()
    assert v["total"] == 2 and v["columns"] == T.profiles["ft_em"].fields
    assert env.c.get(f"{B}/projects/P1/master", params={"profile": "none"}).json()["total"] == 1


def test_uploads_are_limited_and_formulas_are_not_evaluated():
    with pytest.raises(W.WorkbookError):
        W.read_completed(plain(["TAG NUMBER", "FLOW MAX", "FLOW MAX"], [["A", 1, 2]]), "dup.xlsx", T)
    parsed = W.read_completed(plain(["TAG NUMBER", "FLOW MAX"], [["A", "=1+1"]]), "f.xlsx", T)
    assert parsed["rows"] == [] or "FLOW MAX" not in parsed["rows"][0]["values"]
    assert any("formula" in w.lower() for w in parsed["warnings"])


# ───────── output formatting, separate files and columns left out ─────────
def every_cell_is_centred_and_bordered(data: bytes):
    """Checked in the saved XML: openpyxl itself drops the styles of merged cells when it reads a file back."""
    ns = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        styles = ET.fromstring(z.read("xl/styles.xml"))
        cells = ET.fromstring(z.read("xl/worksheets/sheet1.xml")).findall("m:sheetData/m:row/m:c", ns)
    formats = styles.findall("m:cellXfs/m:xf", ns)
    borders = styles.findall("m:borders/m:border", ns)
    _, ws, _head = sheet(data)
    assert len(cells) == ws.max_row * ws.max_column                           # no cell of the table is left unstyled
    for cell in cells:
        xf = formats[int(cell.get("s", 0))]
        a = xf.find("m:alignment", ns)
        assert a is not None and (a.get("horizontal"), a.get("vertical"), a.get("wrapText")) == ("center", "center", "1"), cell.get("r")
        edge = borders[int(xf.get("borderId", 0))]
        assert all(edge.find(f"m:{side}", ns).get("style") == "thin" for side in ("left", "right", "top", "bottom")), cell.get("r")


def unzip(data: bytes) -> dict:
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        return {n: z.read(n) for n in z.namelist()}


def test_every_cell_of_requisition_and_master_is_centred_with_all_borders(env):
    env.sync()
    env.consolidate([("a.xlsx", plain(["TAG NUMBER", "FLOW MAX"], [["10-FIT-001", 4]]))])
    every_cell_is_centred_and_bordered(env.requisition({"profiles": ["ft_em"]}))
    every_cell_is_centred_and_bordered(env.requisition({"profiles": ["ft_em", "lt_radar"], "additional": ["TANK TYPE"]}))
    every_cell_is_centred_and_bordered(env.c.get(f"{B}/projects/P1/master/download").content)


def test_the_title_is_visible_when_opened_and_long_text_gets_a_taller_row(env):
    _, ws, head = sheet(env.requisition({"profiles": ["ft_em"]}, data=iodb([row("FIT-1", EM, service="LONG SERVICE TEXT " * 12)])))
    assert "A1:E1" in {str(m) for m in ws.merged_cells.ranges}
    assert ws.row_dimensions[4].height > 40


def test_separate_files_one_per_instrument_type(env):
    files = unzip(env.requisition({"profiles": ["ft_em", "lt_radar"], "output": "separate"}))
    assert sorted(files) == ["Process_DB_Electromagnetic_Flow_Transmitter.xlsx", "Process_DB_NCR_Level_Transmitter.xlsx"]
    for name, key, tags in (("Process_DB_Electromagnetic_Flow_Transmitter.xlsx", "ft_em", ["10-FIT-001", "20-FIT-001"]),
                            ("Process_DB_NCR_Level_Transmitter.xlsx", "lt_radar", ["LIT-001", "LIT-002"])):
        wb, ws, head = sheet(files[name])
        assert wb.sheetnames == ["PROCESS_DB"] and list(head) == T.ordered([*T.standard, *T.profiles[key].fields])
        assert list(rows_by_tag(files[name])) == tags and [ws.cell(r, 1).value for r in (4, 5)] == [1, 2]
        every_cell_is_centred_and_bordered(files[name])


def test_combined_and_separate_together_and_they_consolidate(env):
    env.sync()
    files = unzip(env.requisition({"profiles": ["ft_em", "lt_radar"], "output": "both", "tags": ["10-FIT-001", "LIT-001"]}))
    assert sorted(files) == ["Process_DB_Electromagnetic_Flow_Transmitter.xlsx", "Process_DB_NCR_Level_Transmitter.xlsx",
                             "Process_DB_Selected_2_Instrument_Types.xlsx"]
    assert list(rows_by_tag(files["Process_DB_Selected_2_Instrument_Types.xlsx"])) == ["10-FIT-001", "LIT-001"]
    done = env.consolidate([("em.xlsx", fill(files["Process_DB_Electromagnetic_Flow_Transmitter.xlsx"], {"10-FIT-001": {"FLOW MAX": 1}})),
                            ("ncr.xlsx", fill(files["Process_DB_NCR_Level_Transmitter.xlsx"], {"LIT-001": {"TANK HEIGHT (mm)": 2}}))])
    assert done["accepted_values"] == 2
    one = unzip(env.requisition({"profiles": ["ft_em"], "output": "both"}))
    assert len(one) == 2                                                      # the two names never collide


def test_select_all_separately_covers_every_instrument_once(env):
    files = unzip(env.requisition({"all": True, "output": "separate"}))
    tags = [t for data in files.values() for t in rows_by_tag(data)]
    assert sorted(tags) == sorted(ELIGIBLE)
    rest = files["Process_DB_Instruments_Without_Profile.xlsx"]
    assert list(rows_by_tag(rest)) == ["RT-001"] and list(sheet(rest)[2]) == T.headings
    both = unzip(env.requisition({"all": True, "output": "both"}))
    assert len(both) == len(files) + 1 and list(rows_by_tag(both["Process_DB_All_Instruments.xlsx"])) == ELIGIBLE


def test_mapped_columns_can_be_left_out_but_never_the_standard_ones(env):
    data = env.requisition({"profiles": ["ft_em"], "excluded": ["FLOW MAX", "REMARKS"]})
    head = sheet(data)[2]
    assert "FLOW MAX" not in head and "REMARKS" not in head and "FLOW MIN" in head and list(head)[:14] == T.standard
    parts = unzip(env.requisition({"profiles": ["ft_em", "lt_radar"], "output": "separate", "excluded": ["PROCESS FLUID"]}))
    assert all("PROCESS FLUID" not in sheet(d)[2] for d in parts.values())
    assert "cannot be removed" in env.requisition({"profiles": ["ft_em"], "excluded": ["TAG NUMBER"]}, expect=400)
    assert "Not a master" in env.requisition({"profiles": ["ft_em"], "excluded": ["INVENTED"]}, expect=400)
    assert "combined, separate or both" in env.requisition({"profiles": ["ft_em"], "output": "pdf"}, expect=400)
    assert list(sheet(env.requisition({"all": True, "excluded": ["FLOW MAX"]}))[2]) == T.headings
