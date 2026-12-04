"""Start afresh: a project's Master Process DB is removed with all it holds and built again from an uploaded IODB, only when the
project ID is typed, and never half. All IODBs and values here are synthetic."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_process_db import B, ELIGIBLE, PT, T, env, iodb, plain, row  # noqa: E402,F401

from app.models.process_db import ProcessBatch, ProcessHistory, ProcessInstrument, ProcessMaster, ProcessValue  # noqa: E402
from app.services import process_db as S  # noqa: E402

NEW = [row("PIT-001", PT), row("PIT-500", PT)]                  # one tag of the old IODB and one new one


def rebuild(env, data=None, pid="P1", confirm="P1", version=None, name="IODB_NEW.xlsx"):
    return env.c.post(f"{B}/projects/{pid}/rebuild", files={"iodb_file": (name, iodb(NEW) if data is None else data)},
                      data={"base_version": env.version(pid) if version is None else version, "confirm": confirm})


def filled(env, pid="P1"):
    env.sync(pid=pid)
    env.consolidate([("a.xlsx", plain(["TAG NUMBER", "FLOW MAX"], [["10-FIT-001", 7]])),
                     ("b.xlsx", plain(["TAG NUMBER", "OPERATING PRESSURE MAX"], [["PIT-001", 10]]))], pid=pid)


def counts(env, pid="P1"):
    with env.S() as db:
        m = db.query(ProcessMaster).filter_by(project_id=pid).one()
        ids = [i.id for i in db.query(ProcessInstrument).filter_by(master_id=m.id)]
        return (len(ids), db.query(ProcessValue).filter(ProcessValue.instrument_id.in_(ids)).count(),
                db.query(ProcessHistory).filter_by(master_id=m.id).count(), m.version, m.iodb_filename)


def test_the_old_master_is_gone_and_a_new_one_holds_only_the_new_iodb(env):
    filled(env)
    version = env.version()
    r = rebuild(env)
    assert r.status_code == 200, r.text
    done = r.json()
    assert done["instruments"] == 2 and done["version"] == version + 1
    assert done["removed"] == {"instruments": len(ELIGIBLE), "values": 2, "history": 2}
    m = env.master()
    assert list(m) == ["PIT-001", "PIT-500"] and m["PIT-001"]["OPERATING PRESSURE MAX"] is None    # even a tag that stays starts empty
    assert counts(env) == (2, 0, 0, version + 1, "IODB_NEW.xlsx")
    st = env.c.get(f"{B}/projects/P1/status").json()
    assert (st["instruments"], st["with_data"], st["retired"]) == (2, 0, 0)
    assert env.c.get(f"{B}/projects/P1/history").json()["entries"] == []
    assert [b["kind"] for b in env.c.get(f"{B}/projects/P1/history").json()["batches"]] == ["start afresh"]
    with env.S() as db:                                                       # nothing of the old master is left behind
        assert (db.query(ProcessMaster).count(), db.query(ProcessInstrument).count(), db.query(ProcessValue).count(),
                db.query(ProcessHistory).count(), db.query(ProcessBatch).count()) == (1, 2, 0, 0, 1)


def test_the_same_iodb_can_be_used_and_work_goes_on_afterwards(env):
    filled(env)
    assert rebuild(env, data=iodb()).status_code == 200
    assert list(env.master()) == ELIGIBLE and counts(env)[1] == 0
    env.consolidate([("c.xlsx", plain(["TAG NUMBER", "FLOW MAX"], [["10-FIT-001", 9]]))])
    assert env.master()["10-FIT-001"]["FLOW MAX"] == 9


@pytest.mark.parametrize("kw,code,words", [
    (dict(confirm=""), 400, "Type the project ID"), (dict(confirm="P2"), 400, "Type the project ID"),
    (dict(version=1), 409, "changed since"), (dict(data=b"not a workbook"), 400, ""),
    (dict(data=iodb([row("FI-001", PT, "SOFT")])), 400, "nothing was removed"),
])
def test_nothing_is_removed_when_it_must_not_be(env, kw, code, words):
    filled(env)
    before = counts(env)
    r = rebuild(env, **kw)
    assert r.status_code == code, r.text
    assert words.lower() in str(r.json()["detail"]).lower() and counts(env) == before


def test_a_failure_while_building_keeps_the_old_master(env, monkeypatch):
    filled(env)
    before = counts(env)

    def failing(*args, **kwargs):
        raise RuntimeError("disk full")

    monkeypatch.setattr(S, "_write_iodb", failing)
    with env.S() as db, pytest.raises(S.ProcessDbError, match="has been retained"):
        from utils.process_db.instruments import analyze_iodb
        S.rebuild(db, "P1", analyze_iodb(iodb(NEW), T), T, "x.xlsx", before[3], "P1", "engineer1")
    assert counts(env) == before


def test_another_projects_master_is_not_touched(env):
    filled(env)
    filled(env, pid="P2")
    other = counts(env, "P2")
    assert rebuild(env).status_code == 200
    assert counts(env, "P2") == other and env.master("P2")["10-FIT-001"]["FLOW MAX"] == 7


def test_an_open_preview_of_the_old_master_cannot_be_applied(env):
    env.sync()
    pv = env.preview([("a.xlsx", plain(["TAG NUMBER", "FLOW MAX"], [["10-FIT-001", 7]]))])
    assert rebuild(env).status_code == 200
    r = env.c.post(f"{B}/projects/P1/consolidate/{pv['batch_id']}/apply", data={"decisions": "{}"})
    assert r.status_code in (404, 409) and counts(env)[1] == 0


def test_a_project_without_a_master_is_told_so_and_must_exist(env):
    r = env.c.post(f"{B}/projects/P1/rebuild", files={"iodb_file": ("x.xlsx", iodb())}, data={"base_version": 0, "confirm": "P1"})
    assert r.status_code == 409 and "Initialise" in r.json()["detail"]
    r = env.c.post(f"{B}/projects/NOPE/rebuild", files={"iodb_file": ("x.xlsx", iodb())}, data={"base_version": 0, "confirm": "NOPE"})
    assert r.status_code == 404
