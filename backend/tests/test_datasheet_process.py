"""Smart Datasheet with a Process DB: tags matched by TAG NUMBER, process data taken from the Process DB, units never guessed.
All data here is made up."""
import hashlib
import io
import json
import zipfile

import openpyxl
import pytest

from utils import datasheet_library as DL
from utils import datasheet_process as PD
from utils import sop_consolidated as SC
from utils import sop_datasheet as SD
from utils.process_db.template import load_template

from test_datasheet_library import ALL, HEADER, api, approval, blank_iodb, form, iodb_for, run, tags_for  # noqa: F401
from test_process_db import B, env, fill  # noqa: F401
from test_sop_two_formats import sop_xlsx

REF = "PRESSURE REFERENCE (GAUGE / ABSOLUTE)"


def pdb(rows: list[dict]) -> bytes:
    """A completed Process DB: a copy of the standard template with one row per dict ({heading: value, "TAG NUMBER": ...})."""
    t = load_template()
    wb = openpyxl.load_workbook(io.BytesIO(t.data))
    ws = wb["PROCESS_DB"]
    for i, row in enumerate(rows):
        for heading, value in row.items():
            ws.cell(row=t.header_row + 1 + i, column=t.column_of[heading], value=value)
    b = io.BytesIO(); wb.save(b); return b.getvalue()


def row(tag, **over):
    base = {"TAG NUMBER": tag, "PROCESS FLUID": "Test water", "OPERATING PRESSURE MIN": 1, "OPERATING PRESSURE NORMAL": 2.5,
            "OPERATING PRESSURE MAX": 4, "PRESSURE UOM": "kg/cm2 g", "OPERATING TEMPERATURE MIN": 0,
            "OPERATING TEMPERATURE NORMAL": 30, "OPERATING TEMPERATURE MAX": 45, "TEMPERATURE UOM": "°C"}
    base.update(over)
    return base


def data_of(rows):
    return PD.load(pdb(rows), "process.xlsx")


def annexure(out: bytes, sheet=None) -> dict:
    """{tag: {column label: value}} of a generated annexure, read by the tag cell of each row."""
    lc = DL.load_context("pt", blank_iodb())
    ann = lc.ctx.annexure
    ws = openpyxl.load_workbook(io.BytesIO(out))[sheet or lc.roles["annexure"]]
    found = {}
    for r in range(ann.data_start + 1, ws.max_row + 1):
        tag = ws.cell(r, ann.tag_col + 1).value
        if tag and str(tag).startswith("PT-"):
            found[str(tag)] = {c.label: ws.cell(r, c.col + 1).value for c in ann.columns}
    return found


def column(values: dict, *words) -> object:
    hits = [v for k, v in values.items() if all(w.lower() in k.lower() for w in words)]
    assert len(hits) == 1, (words, list(values))
    return hits[0]


# ── rules ──────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("header,sub,section,heading", [
    ("PRESSURE (Kg/cm2 g)", "MIN", "", "OPERATING PRESSURE MIN"), ("Pressure(Kg/Cm2.g)", "Normal", "", "OPERATING PRESSURE NORMAL"),
    ("TEMP.(ºC)", "MAX", "", "OPERATING TEMPERATURE MAX"), ("FLOW(lpm)", "NOR", "", "FLOW NORMAL"),
    ("PIPE", "ID(mm)", "", "PIPE ID (mm)"), ("Pipe OD(mm)", "", "", "PIPE OD (mm)"), ("FLUID/SERVICE", "", "", "PROCESS FLUID"),
    ("Fluid", "", "PROCESS CONDITIONS", "PROCESS FLUID"), ("OPERATINGSPECIFIC GRAVITY", "", "", "SPECIFIC GRAVITY NORMAL"),
    ("Tag no", "", "TANK DETAILS", "TANK / VESSEL NUMBER"), ("MOC", "", "TANK DETAILS", "TANK MOC"),
    ("TANK HEIGHT(mtrs)", "", "", "TANK HEIGHT (mm)"), ("C-C DISTANCE(mm)", "", "", "CENTRE-TO-CENTRE CONNECTION DISTANCE"),
    ("CALIBRATED RANGE (Kg/cm2 g)", "", "", "CALIBRATION RANGE MIN"), ("SETPOINT(lpm)", "", "", "SWITCH SETPOINT"),
    ("DO Value(ppm)", "Normal", "", "DISSOLVED OXYGEN"), ("MAX.ALLOWABLE PRESSURE LOSS(mmWC)", "", "", "ALLOWABLE PRESSURE DROP"),
])
def test_rules(header, sub, section, heading):
    rule, _ = PD.rule_for(header, sub, section)
    assert rule and rule.heading == heading


@pytest.mark.parametrize("header,sub,section", [
    ("TAG NO.", "", "GENERAL"), ("Tag No", "", "GENERAL"), ("P & ID NO.", "", ""), ("LINE NO.", "", ""), ("AREA CLASSIFICATION", "", ""),
    ("INSTRUMENT RANGE (Kg/cm2 g)", "", ""), ("INST MODEL NO", "", ""), ("REMARKS", "", ""), ("Type", "", "SENSOR"),
    ("METER RANGE (Nm3/hr)", "MIN", ""), ("Immersion Length (mm)", "", ""), ("DO Value(ppm)", "Min", ""), ("Flow", "", ""),
])
def test_identity_and_instrument_design_columns_are_not_process_data(header, sub, section):
    assert PD.rule_for(header, sub, section) == (None, None)


def test_every_rule_heading_exists_in_the_master_template():
    t = load_template()
    rules = list(PD._SINGLE.values()) + list(PD._LONE.values())
    rules += [PD.rule_for(q, s)[0] for q in PD._TRIPLE for s in ("min", "nor", "max")] + [PD.rule_for("DO Value", "nor")[0]]
    for r in rules:
        for h in (r.heading, r.high, r.uom_heading):
            assert not h or h in t.headings, h


@pytest.mark.parametrize("tid", ALL)
def test_every_standard_template_takes_process_data(tid):
    lc = DL.load_context(tid, blank_iodb())
    got = [c.label for c in lc.ctx.annexure.columns if c.kind == "data" and PD.rule_for(c.header, c.sub)[0]]
    assert len(got) >= 4, got                                   # at least fluid and one MIN / NOR / MAX triple


# ── one value ──────────────────────────────────────────────────────────────────
def value(header, sub="", **values):
    rule, unit = PD.rule_for(header, sub)
    return PD.value_for({k.replace("_", " "): v for k, v in values.items()}, rule, unit)


def test_units():
    p = ("PRESSURE (Kg/cm2 g)", "MIN")
    assert value(*p, OPERATING_PRESSURE_MIN=0, PRESSURE_UOM="kg/cm2(g)") == (0, [])                  # zero is a value
    assert value(*p, OPERATING_PRESSURE_MIN=2, PRESSURE_UOM="Kg/cm²g") == (2, [])
    v, n = value(*p, OPERATING_PRESSURE_MIN=2, PRESSURE_UOM="bar")
    assert v is None and n[0][0] == "unit_mismatch" and "bar" in n[0][1]
    rule, unit = PD.rule_for(*p)
    v, n = PD.value_for({"OPERATING PRESSURE MIN": 2, "PRESSURE UOM": "kg/cm2", REF: "Absolute"}, rule, unit)
    assert v is None and n[0][0] == "unit_mismatch" and "absolute" in n[0][1]
    v, n = value(*p, OPERATING_PRESSURE_MIN=2)
    assert v == 2 and n[0][0] == "unit_unknown"
    v, n = PD.value_for({"TANK HEIGHT (mm)": 4500}, *PD.rule_for("TANK HEIGHT(mtrs)"))
    assert v == 4.5 and n[0][0] == "converted"
    v, n = PD.value_for({"DENSITY (kg/cm3)": 1000}, *PD.rule_for("DENSITY(Kg/m3)"))                  # the template's unit is in doubt
    assert v is None and "1000 kg/cm3" in n[0][1]


def test_ranges():
    rule, unit = PD.rule_for("CALIBRATED RANGE (Kg/cm2 g)")
    both = {"CALIBRATION RANGE MIN": 0, "CALIBRATION RANGE MAX": 10, "CALIBRATION RANGE UOM": "kg/cm2"}
    assert PD.value_for(both, rule, unit) == ("0 - 10", [])
    v, n = PD.value_for({"CALIBRATION RANGE MAX": 10}, rule, unit)
    assert v is None and n[0][0] == "incomplete"
    v, n = PD.value_for({**both, "CALIBRATION RANGE UOM": "mmWC"}, rule, unit)
    assert v is None and n[0][0] == "unit_mismatch"


# ── reading the file ───────────────────────────────────────────────────────────
def test_load_matches_tags_loosely_and_drops_disagreeing_values():
    d = data_of([row("pt-101 "), row("PT-102"), row("PT-102", **{"OPERATING PRESSURE MAX": 9})])
    assert d.values("PT-101")["OPERATING PRESSURE NORMAL"] == 2.5
    assert "OPERATING PRESSURE MAX" not in d.values("PT-102") and d.conflicts[next(iter(d.conflicts))] == ["OPERATING PRESSURE MAX"]
    assert d.values("PT-1") is None and d.values("PT-1010") is None                                 # never a partial match


@pytest.mark.parametrize("data,name", [(b"junk", "a.xlsx"), (blank_iodb(), "iodb.xlsx"), (pdb([]), "empty.xlsx")])
def test_unusable_files_are_refused(data, name):
    with pytest.raises(PD.ProcessDbError):
        PD.load(data, name)


@pytest.mark.parametrize("output", ["combined", "separate", "both"])
def test_the_files_of_process_data_management_are_read(env, output):
    """A filled requisition (combined or separate) and the project's Master Process DB are accepted as they are."""
    env.sync()
    made = env.requisition({"profiles": ["pt"], "output": output} if output == "combined" else {"profiles": ["pt"]})
    done = fill(made, {"PIT-001": {"OPERATING PRESSURE MAX": 10, "PRESSURE UOM": "kg/cm2 g"}})
    assert PD.load(done, "requisition.xlsx").values("PIT-001")["OPERATING PRESSURE MAX"] == 10
    env.consolidate([("PT.xlsx", done)])
    master = env.c.get(f"{B}/projects/P1/master/download").content
    assert PD.load(master, "master.xlsx").values("PIT-001") == {"OPERATING PRESSURE MAX": 10, "PRESSURE UOM": "kg/cm2 g"}


# ── standard template library ──────────────────────────────────────────────────
def test_library_takes_process_data_for_the_matched_tags_only():
    iodb = iodb_for("pt", 3, typ="PRESSURE TRANSMITTER")
    before = hashlib.sha256(iodb).hexdigest()
    tags = tags_for("pt", 3)
    proc = data_of([row(tags[0]), row(tags[1], **{"PRESSURE UOM": "bar", "PROCESS FLUID": "Sludge"}), row("PT-999")])
    out, _, err, failed = DL.generate("pt", iodb, tags, {}, None, HEADER, process=proc)
    assert err is None and not failed
    got = annexure(out)
    assert column(got[tags[0]], "pressure", "nor") == 2.5 and column(got[tags[0]], "temp", "min") == 0
    assert column(got[tags[0]], "fluid") == "Test water"
    plain = annexure(DL.generate("pt", iodb, tags, {}, None, HEADER)[0])
    assert column(got[tags[1]], "pressure", "nor") == column(plain[tags[1]], "pressure", "nor")     # unit differs: IODB value stays
    assert column(got[tags[1]], "temp", "nor") == 30 and column(got[tags[1]], "fluid") == "Sludge"
    assert got[tags[2]] == plain[tags[2]]                                                          # not in the Process DB
    for label in ("P & ID NO.", "LINE NO.", "INST MODEL NO"):
        assert got[tags[0]][label] == plain[tags[0]][label]
    assert hashlib.sha256(iodb).hexdigest() == before


def test_library_validation_reports_what_happened():
    iodb = iodb_for("pt", 3, typ="PRESSURE TRANSMITTER")
    tags = tags_for("pt", 3)
    proc = data_of([row(tags[0]), row(tags[1], **{"PRESSURE UOM": "bar"})])
    res = DL.validate("pt", iodb, tags, {}, None, "PRESSURE TRANSMITTER", HEADER, process=proc)
    codes = {i["code"] for i in res["issues"]}
    assert {"PROCESS_DB_USED", "PROCESS_TAG_MISSING", "PROCESS_UNIT_MISMATCH", "PROCESS_REPLACES_VALUE"} <= codes
    assert res["process_db"]["matched"] == tags[:2] and res["process_db"]["unmatched"] == [tags[2]]
    assert res["process_db"]["digest"] == proc.digest and res["process_db"]["copied"] > 0
    sources = {c["label"]: c["process_column"] for c in res["annexure"]["columns"]}
    assert "OPERATING PRESSURE MIN" in sources.values() and sources["INST MODEL NO"] is None
    assert res["counts"]["ERROR"] == 0 or "PROCESS_NO_TAG_MATCH" not in codes
    without = DL.validate("pt", iodb, tags, {}, None, "PRESSURE TRANSMITTER", HEADER)
    assert "process_db" not in without and not any(i["code"].startswith("PROCESS") for i in without["issues"])


def test_wrong_process_db_is_an_error():
    tags = tags_for("pt", 2)
    res = DL.validate("pt", iodb_for("pt", 2, typ="PRESSURE TRANSMITTER"), tags, {}, None, "PRESSURE TRANSMITTER", HEADER,
                      process=data_of([row("OTHER-1")]))
    assert any(i["code"] == "PROCESS_NO_TAG_MATCH" and i["severity"] == "ERROR" for i in res["issues"])


def test_typed_annexure_values_fill_only_what_both_files_leave_blank():
    tags = tags_for("pt", 1)
    iodb = iodb_for("pt", 1, typ="PRESSURE TRANSMITTER", blank=(1,))
    lc = DL.load_context("pt", iodb)
    cols = {c.label: c.col for c in lc.ctx.annexure.columns}
    nor = next(c for lab, c in cols.items() if "PRESSURE" in lab and "NOR" in lab)
    first = next(c.col for c in lc.ctx.annexure.columns if c.kind == "data")
    out = DL.generate("pt", iodb, tags, {}, None, HEADER, annexure_values={tags[0]: {str(nor): "77", str(first): "typed"}},
                      process=data_of([row(tags[0])]))[0]
    got = annexure(out)[tags[0]]
    assert column(got, "pressure", "nor") == 2.5 and "typed" in got.values()


def test_blank_in_both_files_stays_blank_and_is_asked():
    tags = tags_for("pt", 1)
    lc = DL.load_context("pt", blank_iodb())
    iodb = openpyxl.Workbook(); ws = iodb.active; ws.title = "IODB"
    ws.append(["TAG NO", "INSTRUMENT TYPE", "SIGNAL I/O TYPE"]); ws.append([tags[0], "PRESSURE TRANSMITTER", "AI"])
    b = io.BytesIO(); iodb.save(b)
    res = DL.validate("pt", b.getvalue(), tags, {}, None, "PRESSURE TRANSMITTER", HEADER,
                      process=data_of([row(tags[0], **{"OPERATING PRESSURE MAX": None})]))
    asked = [m["label"] for m in res["annexure"]["missing"]]
    assert any("PRESSURE" in a and "MAX" in a for a in asked) and not any("PRESSURE" in a and "NOR" in a for a in asked)
    assert any(i["code"] == "MISSING_TAG_DATA" and "Process DB or the IODB" in i["message"] for i in res["issues"])
    assert lc.ctx.process is None


# ── uploaded SOP workbook: individual and consolidated ─────────────────────────
def sop_iodb():
    wb = openpyxl.Workbook(); ws = wb.active; ws.title = "IODB"
    ws.append(["TAG NO", "INSTRUMENT TYPE", "SIGNAL I/O TYPE", "SERVICE"])
    for t in ("LT-1", "LT-2"):
        ws.append([t, "LEVEL TRANSMITTER", "AI", "Tank"])
    b = io.BytesIO(); wb.save(b); return b.getvalue()


def sop_row(tag, **over):
    return row(tag, **{"PRESSURE UOM": "bar", "CALIBRATION RANGE MIN": 0, "CALIBRATION RANGE MAX": 5000,
                       "CALIBRATION RANGE UOM": "mm", **over})


def test_individual_datasheets_get_their_own_tags_process_data():
    proc = data_of([sop_row("LT-1"), sop_row("LT-2", **{"OPERATING PRESSURE NORMAL": 3.3})])
    # the made-up SOP's rows state no unit, so the value carries the Process DB's
    out, _, err, failed = SD.generate_with_report(sop_xlsx(), "sop.xlsx", "LT-RADAR", sop_iodb(), "LEVEL TRANSMITTER",
                                                  ["LT-1", "LT-2"], {}, proc)
    assert err is None and not failed
    z = zipfile.ZipFile(io.BytesIO(out))
    for tag, nor in (("LT-1", "2.5 bar"), ("LT-2", "3.3 bar")):
        ws = openpyxl.load_workbook(io.BytesIO(z.read(f"{tag} Datasheet.xlsx"))).active
        assert (ws["F11"].value, ws["H11"].value, ws["J11"].value) == ("1 bar", nor, "4 bar")
        assert ws["F14"].value == "0 - 5000 mm" and ws["F9"].value == tag and ws["F12"].value == "4-20 mA HART"


def test_consolidated_sop_annexure_and_validation():
    proc = data_of([sop_row("LT-1")])
    out, _, err, failed = SC.generate_consolidated(sop_xlsx(), "sop.xlsx", "LT-RADAR", sop_iodb(), "LEVEL TRANSMITTER",
                                                   ["LT-1", "LT-2"], {}, None, proc)
    assert err is None and not failed
    ws = openpyxl.load_workbook(io.BytesIO(out))["ANNEXURE-I"]
    assert (ws["B6"].value, ws["E6"].value, ws["F6"].value, ws["G6"].value) == ("LT-1", 1, 2.5, 4)       # column unit is bar
    assert ws["H6"].value == "0 - 5000" and ws["B7"].value == "LT-2" and ws["F7"].value is None
    for fmt in (SC.CONSOLIDATED, SC.INDIVIDUAL):
        ctx = SC.load_context(sop_xlsx(), "sop.xlsx", "LT-RADAR", sop_iodb(), "LEVEL TRANSMITTER")
        ctx.process = proc
        res = SC.validate(ctx, fmt, ["LT-1", "LT-2"], {}, None)
        assert res["process_db"]["matched"] == ["LT-1"] and res["process_db"]["unmatched"] == ["LT-2"]


# ── API + approval gate ────────────────────────────────────────────────────────
APPROVED_TAGS = ["PT-101", "PT-102"]


def pt_form(approval_id=None, process: bytes | None = None, name="process.xlsx"):
    f = form(approval_id, tags=APPROVED_TAGS, template_id="pt")
    f["data"].update(datasheet_sheet="PT", instrument_type="PRESSURE TRANSMITTER")
    f["files"] = {"iodb_file": ("iodb.xlsx", iodb_for("pt", 2, typ="PRESSURE TRANSMITTER"))}
    if process is not None:
        f["files"]["process_db_file"] = (name, process)
    return f


def pt_approval(db, process: bytes | None):
    from app.auth.models import ApprovalRequest
    rid = approval(db, template_id="pt", tags=APPROVED_TAGS)
    req = db.get(ApprovalRequest, rid)
    payload = json.loads(req.payload_json)
    payload["__iez"]["datasheet"] = "PT"
    if process is not None:
        payload["__iez"]["process_db"] = PD.digest(process)
    req.payload_json = json.dumps(payload); db.commit()
    return rid


def test_api_validate_reads_the_process_db(api):
    f = pt_form(process=pdb([row("PT-101")]))
    r = api.post("/api/sop-datasheet/validate", **f)
    assert r.status_code == 200 and r.json()["process_db"]["matched"] == ["PT-101"]
    assert api.post("/api/sop-datasheet/validate", **pt_form()).json().get("process_db") is None
    bad = api.post("/api/sop-datasheet/validate", **pt_form(process=b"junk"))
    assert bad.status_code == 400 and "Process DB" in bad.json()["detail"]
    assert api.post("/api/sop-datasheet/validate", **pt_form(process=b"a,b", name="p.csv")).status_code == 400


def test_api_generates_only_with_the_approved_process_db(api, db):
    file = pdb([row("PT-101"), row("PT-102", **{"OPERATING PRESSURE NORMAL": 7})])
    with_db, without_db = pt_approval(db, file), pt_approval(db, None)
    for kw in (pt_form(with_db), pt_form(with_db, pdb([row("PT-101")])), pt_form(without_db, file)):
        r, _ = run(api, **kw)
        assert r.status_code == 409 and "Process DB" in r.json()["detail"]
    r, job = run(api, **pt_form(with_db, file))
    assert r.status_code == 202 and job["status"] == "done", (r.text, job)
    got = annexure(api.get("/api/sop-datasheet/download").content)
    assert column(got["PT-101"], "pressure", "nor") == 2.5 and column(got["PT-102"], "pressure", "nor") == 7
    r, job = run(api, **pt_form(without_db))
    assert job["status"] == "done"
