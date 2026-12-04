"""
Creating, restoring, replacing and resetting a project's Process DB. Each operation is one transaction guarded by the version
the user saw: the earlier database stays active until the new one is completely written, and is archived, never lost.
"""
from __future__ import annotations

import gzip
import json
from datetime import date, datetime

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..models.process_db import (ProcessArchive, ProcessBatch, ProcessHistory, ProcessInstrument, ProcessMaster, ProcessSourceFile,
                                 ProcessValue)
from . import process_db as S
from . import process_db_state as state
from utils.process_db.instruments import Analysis
from utils.process_db.template import Template

CHANGED = "The active Master Process DB has changed. Please refresh the database before continuing."
SAVE_FAILED = "Unable to save the Master Process DB. The last successfully saved database has been retained."


def _check(db: Session, project_id: str, base_version: int, replace: bool):
    """-> the active master (or None) when the request is still current and, with one active, replacement was confirmed."""
    if state.token(db, project_id) != base_version:
        raise S.ProcessDbError(CHANGED, 409)
    old = S.get_master(db, project_id)
    if old is not None and not replace:
        raise S.ProcessDbError("A Master Process DB is already active. Confirm that it is to be replaced.", 409)
    return old


def _plain(row) -> dict:
    return {c.name: (v.isoformat() if isinstance(v, (datetime, date)) else v)
            for c in row.__table__.columns for v in [getattr(row, c.name)]}


def _archive(db: Session, m: ProcessMaster, reason: str, user: str) -> dict:
    """Copy the whole database into the archive, then take it out of the live tables. -> what it held."""
    instruments = db.query(ProcessInstrument).filter_by(master_id=m.id).all()
    ids = db.query(ProcessInstrument.id).filter(ProcessInstrument.master_id == m.id)
    values = db.query(ProcessValue).filter(ProcessValue.instrument_id.in_(ids)).all()
    history = db.query(ProcessHistory).filter_by(master_id=m.id).all()
    batches = db.query(ProcessBatch).filter_by(master_id=m.id).all()
    meta = state.describe(db, m)
    data = {"master": _plain(m), "database": meta, "instruments": [_plain(x) for x in instruments],
            "values": [_plain(x) for x in values], "history": [_plain(x) for x in history],
            "batches": [_plain(x) for x in batches if x.status == "applied"]}
    counts = {"instruments": len(instruments), "values": len(values), "history": len(history)}
    db.add(ProcessArchive(project_id=m.project_id, database_uid=meta["id"], reason=reason, version=m.version,
                          source_type=meta["source_type"], source_filename=meta["source_filename"], instruments=len(instruments),
                          values=len(values), data=gzip.compress(json.dumps(data, ensure_ascii=False).encode("utf-8")),
                          archived_by=user))
    db.flush()
    db.query(ProcessValue).filter(ProcessValue.instrument_id.in_(ids)).delete(synchronize_session=False)
    for model in (ProcessHistory, ProcessInstrument, ProcessBatch):
        db.query(model).filter_by(master_id=m.id).delete(synchronize_session=False)
    db.query(ProcessMaster).filter_by(id=m.id).delete(synchronize_session=False)
    db.expunge_all()
    return counts


def read_archive(row: ProcessArchive) -> dict:
    return json.loads(gzip.decompress(row.data).decode("utf-8"))


def _transaction(db: Session, project_id: str, user: str, what: str, work):
    """Run `work` and commit it; any failure leaves the earlier database exactly as it was."""
    try:
        result = work()
        db.commit()
        return result
    except S.ProcessDbError:
        db.rollback()
        raise
    except IntegrityError:
        db.rollback()
        raise S.ProcessDbError(CHANGED, 409)
    except Exception as exc:
        db.rollback()
        try:                                            # the failure itself is worth a record
            state.audit(db, project_id, "process_db_save_failed", user, operation=what, error=type(exc).__name__)
            db.commit()
        except Exception:
            db.rollback()
        raise S.ProcessDbError(SAVE_FAILED, 500) from exc


def create_from_iodb(db: Session, project_id: str, a: Analysis, t: Template, filename: str, base_version: int, replace: bool,
                     user: str, kind: str = "create") -> dict:
    """A new database holding only this IODB's eligible instruments: no value of an earlier database is carried over."""
    if not a.instruments:
        raise S.ProcessDbError("The IODB holds no eligible physical instrument: the Master Process DB was not changed.")

    def work():
        old = _check(db, project_id, base_version, replace)
        removed = None
        if old is not None:
            S._claim(db, old, base_version)             # a concurrent change stops the replacement
            removed = _archive(db, old, "replaced", user)
        m = ProcessMaster(project_id=project_id, version=base_version + 1, template_name=t.name, template_version=t.version,
                          iodb_sha256=a.sha256)
        db.add(m)
        db.flush()
        S._write_iodb(db, m, a, t, filename, user, kind, base_version, {"removed": removed, "total": len(a.instruments)})
        state.activate(db, project_id, "iodb", filename, a.sha256, user)
        state.audit(db, project_id, "process_db_replaced" if removed else "process_db_initialised", user,
                    version=base_version + 1, instruments=len(a.instruments), source=filename)
        return {"replaced": removed is not None, "removed": removed, "instruments": len(a.instruments), "version": base_version + 1}

    return _transaction(db, project_id, user, kind, work)


def restore(db: Session, project_id: str, found: dict, data: bytes, t: Template, base_version: int, replace: bool,
            acknowledged: bool, user: str) -> dict:
    """Activate the database held by an uploaded Process DB workbook (`found` = utils.process_db.restore.inspect)."""
    if found["errors"]:
        raise S.ProcessDbError("Unable to restore the uploaded Process DB. " + " ".join(found["errors"][:6]))
    if found["acknowledge"] and not acknowledged:
        raise S.ProcessDbError("Confirm that you have reviewed what will not be imported: " + " ".join(found["acknowledge"][:6]))
    filename = found["file"]

    def work():
        old = _check(db, project_id, base_version, replace)
        removed = None
        if old is not None:
            S._claim(db, old, base_version)
            removed = _archive(db, old, "replaced", user)
        now = datetime.utcnow()
        version = base_version + 1
        m = ProcessMaster(project_id=project_id, version=version, template_name=t.name, template_version=t.version, iodb_sha256="",
                          iodb_filename="", excluded_json="{}", synced_by=user, synced_at=now)
        db.add(m)
        db.flush()
        uid = state.activate(db, project_id, "process_db", filename, found["sha256"], user)
        batch = ProcessBatch(master_id=m.id, kind="restore", status="applied", base_version=base_version, iodb_sha256="",
                             template_version=t.version, files_json=S._j([{"file": filename, "sha256": found["sha256"]}]),
                             result_json=S._j({"total": len(found["instruments"]), "populated": found["counts"]["populated_values"]}),
                             created_by=user, applied_at=now)
        db.add(batch)
        db.flush()
        rows = []
        for position, x in enumerate(found["instruments"]):
            row = ProcessInstrument(master_id=m.id, tag_key=x["tag_key"], tag=x["tag"], position=position, current=True,
                                    standard_json=S._j(x["standard"]), type_label=x["label"], profile_key=x["profile"], updated_at=now)
            db.add(row)
            rows.append((row, x))
        db.flush()
        db.add_all([ProcessValue(instrument_id=row.id, field=field, value_json=S._j(value), source_file=filename,
                                 source_sheet=found["sheet"], source_row=x["row"], source_revision=x["standard"].get(t.standard[1], ""),
                                 batch_id=batch.id, updated_by=user, updated_at=now)
                    for row, x in rows for field, value in x["values"].items()])
        db.add(ProcessSourceFile(project_id=project_id, database_uid=uid, filename=filename, sha256=found["sha256"], content=data,
                                 uploaded_by=user))
        state.audit(db, project_id, "process_db_replaced" if removed else "process_db_restored", user, version=version,
                    instruments=len(rows), source=filename)
        return {"replaced": removed is not None, "removed": removed, "instruments": len(rows),
                "values": found["counts"]["populated_values"], "version": version}

    return _transaction(db, project_id, user, "restore", work)


def reset(db: Session, project_id: str, base_version: int, user: str) -> dict:
    """Archive the active database and leave the project with none. Repeating it does nothing."""
    if S.get_master(db, project_id) is None:
        return {"reset": False, "version": state.token(db, project_id), "message": "No Master Process DB is active: nothing to reset."}

    def work():
        old = _check(db, project_id, base_version, True)
        if old is None:
            raise S.ProcessDbError(CHANGED, 409)
        S._claim(db, old, base_version)
        state.audit(db, project_id, "process_db_reset", user, version=base_version)
        removed = _archive(db, old, "reset", user)
        state.deactivate(db, project_id, base_version + 1)
        return {"reset": True, "removed": removed, "version": base_version + 1,
                "message": "Master Process DB reset successfully. Create a new database or upload an existing Process DB to continue."}

    return _transaction(db, project_id, user, "reset", work)
