"""
Master Process DB lifecycle: create from an IODB, restore from a Process DB workbook, replace, reset, and the protection of the
active database against failed or out-of-date requests. All IODBs and process values here are synthetic.
"""
import hashlib
import io
import sys
from pathlib import Path

import openpyxl
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_process_db import B, ELIGIBLE, PT, T, env, iodb, plain, row  # noqa: E402,F401

from app.models.document_registry import DocumentAuditLog  # noqa: E402
from app.models.process_db import (ProcessArchive, ProcessBatch, ProcessInstrument, ProcessMaster, ProcessSourceFile,  # noqa: E402
                                   ProcessValue)
from app.services import process_db as S  # noqa: E402
from app.services import process_db_lifecycle as L  # noqa: E402

IODB_B = [row("PIT-001", PT), row("PIT-500", PT)]          # one tag that is also in the first IODB, and a new one
VALUES = [["10-FIT-001", 7.25, None, "m3/h"], ["PIT-001", None, 0, None]]
HEAD = ["TAG NUMBER", "FLOW MAX", "OPERATING PRESSURE MIN", "FLOW UOM"]


def status(env, pid="P1"):
    return env.c.get(f"{B}/projects/{pid}/status").json()


def create(env, data=None, name="IODB_A.xlsx", pid="P1", replace=False, base=None, expect=200):
    data = iodb() if data is None else data
    p = env.c.post(f"{B}/projects/{pid}/create/preview", files={"iodb_file": (name, data)})
    assert p.status_code == 200, p.text
    r = env.c.post(f"{B}/projects/{pid}/create", files={"iodb_file": (name, data)},
                   data={"base_version": p.json()["base_version"] if base is None else base, "iodb_sha256": p.json()["sha256"],
                         "replace": replace})
    assert r.status_code == expect, r.text
    return r.json()


def review(env, data, name="Process_DB.xlsx", pid="P1", sheet="", expect=200):
    r = env.c.post(f"{B}/projects/{pid}/restore/preview", files={"file": (name, data)}, data={"sheet": sheet})
    assert r.status_code == expect, r.text
    return r.json()


def restore(env, data, name="Process_DB.xlsx", pid="P1", replace=False, ack=False, base=None, sheet="", expect=200):
    p = review(env, data, name, pid, sheet)
    r = env.c.post(f"{B}/projects/{pid}/restore", files={"file": (name, data)},
                   data={"base_version": p["base_version"] if base is None else base, "sha256": p["sha256"], "replace": replace,
                         "acknowledged": ack, "sheet": sheet})
    assert r.status_code == expect, r.text
    return r.json()


def reset(env, pid="P1", version=None, expect=200):
    r = env.c.post(f"{B}/projects/{pid}/reset", data={"base_version": status(env, pid)["token"] if version is None else version})
    assert r.status_code == expect, r.text
    return r.json()


def download(env, pid="P1") -> bytes:
    r = env.c.get(f"{B}/projects/{pid}/master/download")
    assert r.status_code == 200, r.text
    return r.content


def table(data: bytes) -> list:
    ws = openpyxl.load_workbook(io.BytesIO(data))["PROCESS_DB"]
    return [[c.value for c in r] for r in ws.iter_rows()]


def filled(env, pid="P1"):
    create(env, pid=pid)
    env.consolidate([("req.xlsx", plain(HEAD, VALUES))], pid=pid)


def count(env, model):
    with env.S() as db:
        return db.query(model).count()


def test_a_new_database_is_saved_and_described(env):
    assert status(env)["initialised"] is False and status(env)["token"] == 0
    done = create(env)
    assert done["instruments"] == len(ELIGIBLE) and done["message"] == "New Master Process DB created and saved successfully."
    st = status(env)
    assert st["database"]["source_type"] == "iodb" and st["database"]["source_filename"] == "IODB_A.xlsx"
    assert st["database"]["updated_by"] == "engineer1" and st["completeness"]["percent"] == 0
    assert list(env.master()) == ELIGIBLE


def test_download_reset_and_restore_keeps_every_value(env):
    filled(env)
    first = download(env)
    done = reset(env)
    assert done["reset"] and status(env) == {"initialised": False, "project_id": "P1", "token": done["version"]}
    assert env.c.get(f"{B}/projects/P1/master/download").status_code == 409
    assert (count(env, ProcessMaster), count(env, ProcessInstrument), count(env, ProcessValue), count(env, ProcessBatch)) == (0, 0, 0, 0)

    restored = restore(env, first, "Process_DB_Master_P1_v2.xlsx")
    assert restored["instruments"] == len(ELIGIBLE) and restored["values"] == 3
    st = status(env)
    assert st["database"]["source_type"] == "process_db" and st["with_data"] == 2
    again = download(env)
    assert table(again) == table(first)                               # same cells: zero, decimals, text and blanks included
    values = env.master()
    assert values["PIT-001"]["OPERATING PRESSURE MIN"] == 0 and values["10-FIT-001"]["FLOW MAX"] == 7.25
    assert values["PIT-001"]["FLOW MAX"] is None
    with env.S() as db:                                               # the uploaded workbook is kept exactly as it came
        kept = db.query(ProcessSourceFile).one()
        assert kept.content == first and kept.sha256 == hashlib.sha256(first).hexdigest()


def test_work_goes_on_after_a_restore(env):
    filled(env)
    data = download(env)
    reset(env)
    restore(env, data)
    env.consolidate([("more.xlsx", plain(["TAG NUMBER", "OPERATING PRESSURE MAX", "FLOW MAX"], [["PIT-001", 12, None]]))])
    m = env.master()
    assert (m["PIT-001"]["OPERATING PRESSURE MAX"], m["PIT-001"]["OPERATING PRESSURE MIN"], m["10-FIT-001"]["FLOW MAX"]) == (12, 0, 7.25)


def test_a_replacement_needs_confirmation_and_carries_nothing_over(env):
    filled(env)
    before = table(download(env))
    create(env, iodb(IODB_B), "IODB_B.xlsx", expect=409)              # not confirmed
    assert table(download(env)) == before
    done = create(env, iodb(IODB_B), "IODB_B.xlsx", replace=True)
    assert done["replaced"] and done["message"] == "Master Process DB replaced successfully."
    m = env.master()
    assert list(m) == ["PIT-001", "PIT-500"] and m["PIT-001"]["OPERATING PRESSURE MIN"] is None
    with env.S() as db:
        a = db.query(ProcessArchive).one()
        held = L.read_archive(a)
        assert a.reason == "replaced" and a.instruments == len(ELIGIBLE) and a.values == 3
        assert len(held["values"]) == 3 and held["history"]           # nothing is lost
        actions = [x.action for x in db.query(DocumentAuditLog).filter_by(module="process_db").order_by(DocumentAuditLog.id)]
    assert actions == ["process_db_initialised", "process_db_consolidated", "process_db_replaced"]


def test_reset_is_archived_and_repeating_it_does_nothing(env):
    filled(env)
    version = status(env)["token"]
    assert reset(env)["reset"] is True
    assert reset(env, version=version)["reset"] is False and reset(env)["reset"] is False
    assert count(env, ProcessArchive) == 1 and count(env, ProcessMaster) == 0


def test_reset_affects_only_its_project(env):
    filled(env)
    filled(env, pid="P2")
    other = table(download(env, "P2"))
    reset(env)
    assert status(env)["initialised"] is False and table(download(env, "P2")) == other
    assert env.c.post(f"{B}/projects/NOPE/reset", data={"base_version": 0}).status_code == 404


def test_out_of_date_requests_cannot_change_a_reset_or_new_database(env):
    create(env)
    old = env.preview([("req.xlsx", plain(HEAD, VALUES))])
    old_version = status(env)["token"]
    old_id = status(env)["database"]["id"]
    reset(env)
    create(env, iodb(IODB_B), "IODB_B.xlsx")
    assert status(env)["token"] > old_version                         # versions never restart
    r = env.c.post(f"{B}/projects/P1/consolidate/{old['batch_id']}/apply", data={"decisions": "{}", "base_version": old["base_version"]})
    assert r.status_code == 409 and "has changed" in r.json()["detail"]
    r = env.c.post(f"{B}/projects/P1/consolidate/preview", files=[("files", ("req.xlsx", plain(HEAD, VALUES)))],
                   data={"database_id": old_id})
    assert r.status_code == 409
    reset(env, version=old_version, expect=409)                       # a confirmation for an earlier version
    create(env, replace=True, base=old_version, expect=409)
    assert list(env.master()) == ["PIT-001", "PIT-500"] and env.master()["PIT-001"]["OPERATING PRESSURE MIN"] is None


def test_a_failed_save_leaves_the_active_database(env, monkeypatch):
    filled(env)
    before = table(download(env))

    def broken(*args, **kwargs):
        raise RuntimeError("disk full")

    monkeypatch.setattr(S, "_write_iodb", broken)
    done = create(env, iodb(IODB_B), "IODB_B.xlsx", replace=True, expect=500)
    assert done["detail"] == L.SAVE_FAILED
    assert table(download(env)) == before and count(env, ProcessArchive) == 0
    with env.S() as db:
        assert db.query(DocumentAuditLog).filter_by(action="process_db_save_failed").count() == 1


def test_a_failed_consolidation_save_changes_nothing(env, monkeypatch):
    create(env)
    p = env.preview([("req.xlsx", plain(HEAD, VALUES))])
    monkeypatch.setattr(S, "_history", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("storage failed")))
    r = env.c.post(f"{B}/projects/P1/consolidate/{p['batch_id']}/apply", data={"decisions": "{}"})
    assert r.status_code == 500 and r.json()["detail"] == L.SAVE_FAILED
    assert status(env)["with_data"] == 0 and count(env, ProcessValue) == 0


def test_the_database_is_still_there_after_a_restart(env):
    filled(env)
    engine = create_engine(env.url)                                   # a new connection to the same storage
    with sessionmaker(bind=engine)() as db:
        assert db.query(ProcessMaster).filter_by(project_id="P1").count() == 1 and db.query(ProcessValue).count() == 3


# ── the workbook being restored ────────────────────────────────────────────────────────────────────────────────
ID = ["TAG NUMBER", "INSTRUMENT NAME", "INSTRUMENT MEASURING TYPE"]


def book(headings, rows, name="PROCESS_DB"):
    return plain(headings, rows, name)


def test_an_older_workbook_with_a_recorded_heading_and_missing_columns(env):
    data = book(ID + ["DENSITY (kg/cm3)"], [["PIT-001", "PRESSURE TRANSMITTER", "", 0.000998]])
    p = review(env, data)
    assert p["errors"] == [] and p["columns"]["historical"][0]["read_as"] == "DENSITY (kg/m3)"
    assert "SERVICE" in p["columns"]["missing_optional"]
    restore(env, data)
    m = env.master()["PIT-001"]
    assert m["DENSITY (kg/m3)"] == 998 and m["SERVICE"] is None


def test_unknown_columns_and_untagged_rows_are_reported_before_import(env):
    data = book(ID + ["FLOW MAX", "MAXIMUM FLOWRATE"], [["10-FIT-001", "FLOW TRANSMITTER - ELECTROMAGNETIC", "", 5, 99],
                                                         [None, None, None, 7, None]])
    p = review(env, data)
    assert p["columns"]["unknown"][0]["heading"] == "MAXIMUM FLOWRATE" and p["columns"]["unknown"][0]["samples"][0]["value"] == 99
    assert len(p["acknowledge"]) == 2 and p["counts"]["populated_values"] == 1
    restore(env, data, expect=400)                                    # not without confirmation
    assert status(env)["initialised"] is False
    restore(env, data, ack=True)
    assert env.master()["10-FIT-001"]["FLOW MAX"] == 5                # never mapped onto a similar column


def test_conflicting_duplicates_block_and_identical_ones_merge(env):
    name = "PRESSURE TRANSMITTER"
    bad = book(ID + ["OPERATING PRESSURE MAX"], [["PIT-001", name, "", 10], ["pit-001", name, "", 11]])
    p = review(env, bad)
    assert p["duplicates"][0]["differs"][0] == {"field": "OPERATING PRESSURE MAX", "values": [10, 11]} and p["errors"]
    restore(env, bad, expect=400)
    same = book(ID + ["OPERATING PRESSURE MAX"], [["PIT-001", name, "", 10], ["PIT-001", name, "", 10]])
    assert review(env, same)["counts"]["identical_duplicates"] == 1
    assert restore(env, same)["instruments"] == 1


@pytest.mark.parametrize("headings,rows,why", [
    (["TAG NUMBER", "FLOW MAX"], [["PIT-001", 1]], "Mandatory"),
    (ID + ["FLOW MAX", "FLOW MAX"], [["PIT-001", "PRESSURE TRANSMITTER", "", 1, 2]], "twice"),
    (ID, [], "no instrument"),
])
def test_an_invalid_workbook_never_touches_the_active_database(env, headings, rows, why):
    filled(env)
    before = table(download(env))
    data = book(headings, rows)
    assert any(why in e for e in review(env, data)["errors"])
    restore(env, data, replace=True, expect=400)
    assert table(download(env)) == before


def test_files_that_are_not_a_process_db_are_refused(env):
    review(env, b"not a workbook", expect=400)
    review(env, book(["A", "B"], [[1, 2]]), expect=400)
    review(env, book(ID, [["PIT-001", "X", ""]]), name="db.csv", expect=400)


def test_with_two_candidate_sheets_the_user_chooses(env):
    wb = openpyxl.Workbook()
    for i, name in enumerate(("Sheet A", "Sheet B")):
        ws = wb.active if i == 0 else wb.create_sheet()
        ws.title = name
        ws.append(ID)
        ws.append([f"PIT-00{i + 1}", "PRESSURE TRANSMITTER", ""])
    buf = io.BytesIO()
    wb.save(buf)
    p = review(env, buf.getvalue())
    assert p["needs_sheet"] and p["sheets"] == ["Sheet A", "Sheet B"]
    restore(env, buf.getvalue(), sheet="Sheet B")
    assert list(env.master()) == ["PIT-002"]


def test_a_workbook_of_another_project_is_refused(env):
    filled(env, pid="P2")
    data = download(env, "P2")
    assert any("project 'P2'" in e for e in review(env, data)["errors"])
    restore(env, data, expect=400)
    assert status(env)["initialised"] is False


def test_two_users_of_one_project_cannot_overwrite_each_other(env):
    create(env)
    first = env.preview([("a.xlsx", plain(["TAG NUMBER", "FLOW MAX"], [["10-FIT-001", 1]]))])
    env.user["name"] = "engineer2"
    second = env.preview([("b.xlsx", plain(["TAG NUMBER", "FLOW MAX"], [["10-FIT-001", 2]]))])
    env.apply(second)
    env.user["name"] = "engineer1"
    assert "changed" in env.apply(first, expect=409)["detail"]          # made before engineer2 saved
    assert env.master()["10-FIT-001"]["FLOW MAX"] == 2
    assert status(env)["database"]["updated_by"] == "engineer2"


def test_conflicting_values_after_a_restore_need_a_decision(env):
    filled(env)
    data = download(env)
    reset(env)
    restore(env, data)
    p = env.preview([("x.xlsx", plain(["TAG NUMBER", "FLOW MAX"], [["10-FIT-001", 8]])),
                     ("y.xlsx", plain(["TAG NUMBER", "FLOW MAX"], [["10-FIT-001", 9]]))])
    clash = next(i for i in p["items"] if i["field"] == "FLOW MAX")
    assert clash["kind"] == "conflict" and clash["existing"] == 7.25 and clash["default"] == "retain"
    env.apply(p)                                                       # no decision: the restored value stays
    assert env.master()["10-FIT-001"]["FLOW MAX"] == 7.25
