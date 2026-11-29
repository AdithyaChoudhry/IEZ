"""The density column is in kg/m3. Values entered under the earlier heading "DENSITY (kg/cm3)" are converted, never relabelled."""
import io
import json

import openpyxl
import pytest

from utils import datasheet_library as DL
from utils import datasheet_process as PD
from utils import sop_consolidated as SC
from utils.process_db.template import load_template
from utils.process_db.units import NEW_DENSITY, OLD_DENSITY, density_from_kg_cm3

from app.models.process_db import ProcessBatch, ProcessHistory, ProcessInstrument, ProcessMaster, ProcessValue
from app.services import process_db as S
from test_process_db import B, env, fill, plain  # noqa: F401


@pytest.mark.parametrize("typed,expected", [
    (0.000998, 998), (0.001035, 1035), (1.2e-07, 0.12), (8.0319e-06, 8.0319), (0.0014, 1400), ("0.00105", 1050), (0, 0),
    (0.0136, 13600), ("NA", "NA"), ("TBD", "TBD"), (None, None),
])
def test_exact_conversion(typed, expected):
    assert density_from_kg_cm3(typed) == (expected, True)


@pytest.mark.parametrize("typed", [998, 1.2, -0.001, "998 kg/m3", "approx 0.001"])
def test_what_cannot_be_kg_per_cm3_is_never_converted(typed):
    assert density_from_kg_cm3(typed) == (None, False)


def test_the_template_is_headed_kg_per_m3_and_still_recognises_the_old_heading():
    t = load_template()
    assert NEW_DENSITY in t.headings and OLD_DENSITY not in t.headings
    assert t.heading("density (KG/CM3)") == NEW_DENSITY
    assert not any("density" in w.lower() for w in t.warnings)
    text = {str(c.value) for ws in openpyxl.load_workbook(io.BytesIO(t.data)).worksheets for r in ws.iter_rows() for c in r}
    assert OLD_DENSITY not in text and not any("confirm the intended" in v.lower() and "kg/cm3" in v for v in text)


def test_an_old_file_is_converted_and_says_so():
    data = plain(["TAG NUMBER", OLD_DENSITY, "PROCESS FLUID"], [["A-1", 0.000998, "Water"], ["A-2", 998, "Water"], ["A-3", None, "Air"]])
    d = PD.load(data, "old.xlsx")
    assert d.values("A-1")[NEW_DENSITY] == 998 and NEW_DENSITY not in d.values("A-2") and NEW_DENSITY not in d.values("A-3")
    assert any("1 value(s) were converted" in w for w in d.warnings)
    assert any("not read (row 3)" in w for w in d.warnings)


def test_a_new_file_is_taken_as_typed():
    d = PD.load(plain(["TAG NUMBER", NEW_DENSITY], [["A-1", 998]]), "new.xlsx")
    assert d.values("A-1") == {NEW_DENSITY: 998} and not any("convert" in w for w in d.warnings)


def test_a_file_with_both_headings_is_refused():
    with pytest.raises(PD.ProcessDbError, match="appears twice"):
        PD.load(plain(["TAG NUMBER", NEW_DENSITY, OLD_DENSITY], [["A-1", 998, 0.000998]]), "both.xlsx")


@pytest.mark.parametrize("heading,typed", [(NEW_DENSITY, 998), (OLD_DENSITY, 0.000998)])
def test_the_datasheet_density_column_gets_kg_per_m3(heading, typed):
    wb = openpyxl.Workbook(); ws = wb.active; ws.title = "IODB"
    ws.append(["TAG NO", "INSTRUMENT TYPE", "SIGNAL I/O TYPE"]); ws.append(["FE-1", "FLOW ELEMENT", "-"])
    b = io.BytesIO(); wb.save(b)
    lc = DL.load_context("fe_orifice", b.getvalue())
    lc.ctx.process = PD.load(plain(["TAG NUMBER", heading], [["FE-1", typed]]), "p.xlsx")
    row = SC.annexure_records(lc.ctx, ["FE-1"], {}, {})[0]
    col = next(c.col for c in lc.ctx.annexure.columns if c.label.upper().startswith("DENSITY"))
    assert row[col] == 998


# ── values already saved in a master ──────────────────────────────────────────
def saved(env, values):
    """A synchronised master holding `values` {tag: number} under the old heading, as saved before the correction."""
    env.sync()
    with env.S() as db:
        for tag, v in values.items():
            inst = db.query(ProcessInstrument).filter(ProcessInstrument.tag == tag).one()
            db.add(ProcessValue(instrument_id=inst.id, field=OLD_DENSITY, value_json=json.dumps(v), source_file="old.xlsx",
                                source_row=4, updated_by="engineer1"))
        db.commit()


def test_saved_values_move_to_the_new_heading_once(env):
    saved(env, {"10-FIT-001": 0.000998, "PIT-001": 1.2e-07, "LIT-002": 998})
    with env.S() as db:
        version = db.query(ProcessMaster).one().version
        dry = S.convert_density_unit(db, "tester", apply=False)
        assert (dry["found"], dry["converted"], dry["skipped"], dry["applied"]) == (3, 2, [998], False)
        assert db.query(ProcessValue).filter_by(field=OLD_DENSITY).count() == 3
        done = S.convert_density_unit(db, "tester")
        assert done["applied"] and done["converted"] == 2
        assert db.query(ProcessMaster).one().version == version + 1
        assert db.query(ProcessValue).filter_by(field=OLD_DENSITY).count() == 1          # the impossible one is left to be checked
        history = db.query(ProcessHistory).filter_by(action="unit converted").all()
        assert sorted((json.loads(h.previous_json), json.loads(h.new_json)) for h in history) == [(1.2e-07, 0.12), (0.000998, 998)]
        assert db.query(ProcessBatch).filter_by(kind="unit conversion").count() == 1
        again = S.convert_density_unit(db, "tester")
        assert again["converted"] == 0 and db.query(ProcessMaster).one().version == version + 1
    m = env.master()
    assert (m["10-FIT-001"][NEW_DENSITY], m["PIT-001"][NEW_DENSITY], m["LIT-002"][NEW_DENSITY]) == (998, 0.12, None)
    shown = env.c.get(f"{B}/projects/P1/history", params={"tag": "10-FIT-001"}).json()
    assert shown["entries"][0]["action"] == "unit converted" and shown["batches"][0]["kind"] == "unit conversion"
    master_file = env.c.get(f"{B}/projects/P1/master/download").content
    assert PD.load(master_file, "master.xlsx").values("10-FIT-001") == {NEW_DENSITY: 998}


def test_a_value_already_in_kg_per_m3_is_not_overwritten(env):
    saved(env, {"10-FIT-001": 0.000998})
    with env.S() as db:
        inst = db.query(ProcessInstrument).filter(ProcessInstrument.tag == "10-FIT-001").one()
        db.add(ProcessValue(instrument_id=inst.id, field=NEW_DENSITY, value_json="1005", updated_by="engineer1"))
        db.commit()
        r = S.convert_density_unit(db, "tester")
        assert r["converted"] == 0 and r["skipped"] == [0.000998] and not r["applied"]
    assert env.master()["10-FIT-001"][NEW_DENSITY] == 1005


def test_an_old_filled_file_is_consolidated_in_kg_per_m3(env):
    env.sync()
    done = env.consolidate([("old.xlsx", plain(["TAG NUMBER", OLD_DENSITY], [["PIT-001", 0.001]]))])
    assert done["accepted_values"] == 1 and env.master()["PIT-001"][NEW_DENSITY] == 1000
