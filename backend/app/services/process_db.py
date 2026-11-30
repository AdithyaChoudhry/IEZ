"""
The project Master Process DB: synchronisation with the authoritative IODB, consolidation of completed files, views and export.

Rules kept here:
  * columns A-N come only from an IODB synchronisation; an upload never changes them;
  * every change is one database transaction, guarded by the master's version number: a preview made against an older version,
    another IODB or another template is refused and nothing is written;
  * values are never deleted by a synchronisation or by a blank cell; retired instruments keep theirs outside the current DB;
  * only "start afresh" (rebuild), confirmed by typing the project ID, removes a project's master with all it holds.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime
from typing import Optional

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..models.process_db import ProcessBatch, ProcessHistory, ProcessInstrument, ProcessMaster, ProcessValue

from utils.process_db import consolidate as C
from utils.process_db import workbook as W
from utils.process_db.instruments import Analysis
from utils.process_db.template import Template
from utils.process_db.units import NEW_DENSITY, OLD_DENSITY, density_from_kg_cm3

_LIST_CAP = 500


class ProcessDbError(Exception):
    def __init__(self, message: str, code: int = 400):
        super().__init__(message)
        self.code = code


def _j(value) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def get_master(db: Session, project_id: str) -> Optional[ProcessMaster]:
    return db.query(ProcessMaster).filter_by(project_id=project_id).first()


def require_master(db: Session, project_id: str) -> ProcessMaster:
    m = get_master(db, project_id)
    if m is None:
        raise ProcessDbError("This project has no Master Process DB yet. Initialise it from the project's IODB first.", 409)
    return m


def _instruments(db: Session, master_id: int, current: Optional[bool] = True) -> list:
    q = db.query(ProcessInstrument).filter_by(master_id=master_id)
    if current is not None:
        q = q.filter_by(current=current)
    return q.order_by(ProcessInstrument.position, ProcessInstrument.id).all()


def _values(db: Session, master_id: int) -> dict:
    """{instrument id: {field: ProcessValue}}"""
    out: dict = {}
    q = db.query(ProcessValue).join(ProcessInstrument, ProcessInstrument.id == ProcessValue.instrument_id) \
          .filter(ProcessInstrument.master_id == master_id)
    for v in q.all():
        out.setdefault(v.instrument_id, {})[v.field] = v
    return out


def snapshot(db: Session, master: ProcessMaster) -> dict:
    """{tag key: {"tag", "standard", "values", "profile", "id"}} of the current instruments."""
    values = _values(db, master.id)
    return {i.tag_key: {"id": i.id, "tag": i.tag, "standard": json.loads(i.standard_json), "profile": i.profile_key,
                        "values": {f: json.loads(v.value_json) for f, v in values.get(i.id, {}).items()}}
            for i in _instruments(db, master.id)}


def status(db: Session, project_id: str, t: Template) -> dict:
    m = get_master(db, project_id)
    if m is None:
        return {"initialised": False, "project_id": project_id}
    items = _instruments(db, m.id)
    values = _values(db, m.id)
    cover = {"complete": 0, "partial": 0, "pending": 0, "unmapped": 0}
    with_data = flagged = 0
    for i in items:
        held = {f: json.loads(v.value_json) for f, v in values.get(i.id, {}).items()}
        cover[C.coverage(t, i.profile_key, held)["status"]] += 1
        with_data += bool(held)
        flagged += bool(i.review_flag)
    retired = db.query(ProcessInstrument).filter_by(master_id=m.id, current=False).count()
    schema = sorted({f for per in values.values() for f in per} - set(t.headings))
    return {"initialised": True, "project_id": project_id, "version": m.version, "iodb_filename": m.iodb_filename,
            "iodb_sha256": m.iodb_sha256, "synced_at": m.synced_at.isoformat() + "Z", "synced_by": m.synced_by,
            "template": {"name": m.template_name, "version": m.template_version, "current": m.template_version == t.version},
            "instruments": len(items), "with_data": with_data, "coverage": cover, "flagged": flagged, "retired": retired,
            "values_outside_schema": schema}


# ── IODB synchronisation ──────────────────────────────────────────────────────────────────────────────────────
def sync_preview(db: Session, project_id: str, a: Analysis, t: Template, filename: str) -> dict:
    m = get_master(db, project_id)
    existing = {i.tag_key: i for i in _instruments(db, m.id, None)} if m else {}
    values = _values(db, m.id) if m else {}
    new, returning, revised, classified, removed, unchanged = [], [], [], [], [], 0
    incoming = {x.tag_key: x for x in a.instruments}
    for key, x in incoming.items():
        old = existing.get(key)
        if old is None:
            new.append(x.tag)
            continue
        if not old.current:
            returning.append(x.tag)
        before = json.loads(old.standard_json)
        changes = [{"field": h, "from": before.get(h, ""), "to": v} for h, v in x.standard.items() if before.get(h, "") != v]
        kind = [c for c in changes if c["field"] in (t.standard[7], t.standard[8])]
        if kind or (old.profile_key or None) != x.profile:
            classified.append({"tag": x.tag, "from": old.type_label, "to": x.label, "profile_from": old.profile_key, "profile_to": x.profile,
                               "has_data": bool(values.get(old.id))})
        if changes:
            revised.append({"tag": x.tag, "changes": changes})
        elif old.current and not kind and (old.profile_key or None) == x.profile:
            unchanged += 1
    for key, old in existing.items():
        if old.current and key not in incoming:
            removed.append({"tag": old.tag, "reason": a.excluded.get(key) or "not in the new IODB", "has_data": bool(values.get(old.id))})
    dropped_columns = sorted({f for per in values.values() for f in per} - set(t.headings))
    template_changed = bool(m) and m.template_version != t.version
    differs = bool(new or returning or revised or classified or removed or template_changed) or m is None
    return {"initialisation": m is None, "base_version": m.version if m else 0, "iodb_sha256": a.sha256, "iodb_filename": filename,
            "same_iodb": bool(m) and m.iodb_sha256 == a.sha256, "differs": differs, "template_changed": template_changed,
            "removed_template_columns_with_data": dropped_columns,
            "counts": {"new": len(new), "returning": len(returning), "unchanged": unchanged, "revised": len(revised),
                       "classification_changed": len(classified), "removed": len(removed), "total": len(incoming)},
            "new": new[:_LIST_CAP], "returning": returning[:_LIST_CAP], "revised": revised[:_LIST_CAP],
            "classification_changed": classified[:_LIST_CAP], "removed": removed[:_LIST_CAP], "summary": a.summary}


def sync_apply(db: Session, project_id: str, a: Analysis, t: Template, filename: str, base_version: int, user: str) -> dict:
    if not a.instruments:
        raise ProcessDbError("The IODB holds no eligible physical instrument: the Master Process DB was not changed.")
    preview = sync_preview(db, project_id, a, t, filename)
    m = get_master(db, project_id)
    if (m.version if m else 0) != base_version:
        raise ProcessDbError("The Master Process DB changed since this preview. Review the changes again.", 409)
    if m and not preview["differs"] and m.iodb_sha256 == a.sha256:
        return {**preview, "applied": False, "message": "The Master Process DB is already up to date with this IODB."}
    try:
        if m is None:
            m = ProcessMaster(project_id=project_id, version=0, template_name=t.name, template_version=t.version, iodb_sha256=a.sha256)
            db.add(m)
            db.flush()
        _claim(db, m, base_version)
        _write_iodb(db, m, a, t, filename, user, "iodb sync", base_version, preview["counts"])
        db.commit()
    except IntegrityError:                                                   # two people initialising the same project at once
        db.rollback()
        raise ProcessDbError("Someone else changed the Master Process DB meanwhile. Nothing was written: review the changes again.", 409)
    except Exception:
        db.rollback()
        raise
    return {**preview, "applied": True, "version": get_master(db, project_id).version,
            "message": "Master Process DB initialised." if preview["initialisation"] else "Master Process DB synchronised with the IODB."}


def _write_iodb(db: Session, m: ProcessMaster, a: Analysis, t: Template, filename: str, user: str, kind: str, base_version: int,
                result: dict) -> None:
    """Write the IODB's instruments into the master and record the batch. The caller commits."""
    existing = {i.tag_key: i for i in _instruments(db, m.id, None)}
    values = _values(db, m.id)
    now = datetime.utcnow()
    incoming = set()
    for position, x in enumerate(a.instruments):
        incoming.add(x.tag_key)
        row = existing.get(x.tag_key)
        if row is None:
            row = ProcessInstrument(master_id=m.id, tag_key=x.tag_key, tag=x.tag)
            db.add(row)
        elif values.get(row.id) and ((row.profile_key or None) != x.profile or row.type_label != x.label):
            row.review_flag = (f"Instrument type changed from '{row.type_label}' to '{x.label}' on {now:%d.%m.%Y}: "
                               "check that the collected process data still applies.")
        row.tag, row.position, row.current, row.retired_reason = x.tag, position, True, None
        row.standard_json, row.type_label, row.profile_key, row.updated_at = _j(x.standard), x.label, x.profile, now
    for key, row in existing.items():
        if row.current and key not in incoming:
            row.current, row.updated_at = False, now
            row.retired_reason = a.excluded.get(key) or "not in the new IODB"
    m.template_name, m.template_version, m.iodb_sha256, m.iodb_filename = t.name, t.version, a.sha256, filename
    m.excluded_json, m.synced_by, m.synced_at = _j(a.excluded), user, now
    db.add(ProcessBatch(master_id=m.id, kind=kind, status="applied", base_version=base_version, iodb_sha256=a.sha256,
                        template_version=t.version, files_json=_j([{"file": filename, "sha256": a.sha256}]),
                        result_json=_j(result), created_by=user, applied_at=now))


def rebuild(db: Session, project_id: str, a: Analysis, t: Template, filename: str, base_version: int, confirm: str, user: str) -> dict:
    """
    Start afresh: the project's master - instruments, process values, history and previews - is removed for good and a new one
    is built from this IODB, all in one transaction. `confirm` is the project ID as typed by the user.
    """
    if (confirm or "").strip() != project_id:
        raise ProcessDbError(f"Type the project ID '{project_id}' to confirm. Nothing was removed.")
    if not a.instruments:
        raise ProcessDbError("The IODB holds no eligible physical instrument: nothing was removed.")
    old = require_master(db, project_id)
    if old.version != base_version:
        raise ProcessDbError("The Master Process DB changed since this screen was loaded. Check it again: nothing was removed.", 409)
    try:
        _claim(db, old, base_version)                                        # a concurrent change stops the removal
        ids = db.query(ProcessInstrument.id).filter(ProcessInstrument.master_id == old.id)
        removed = {"values": db.query(ProcessValue).filter(ProcessValue.instrument_id.in_(ids)).delete(synchronize_session=False),
                   "history": db.query(ProcessHistory).filter_by(master_id=old.id).delete(synchronize_session=False),
                   "instruments": db.query(ProcessInstrument).filter_by(master_id=old.id).delete(synchronize_session=False)}
        db.query(ProcessBatch).filter_by(master_id=old.id).delete(synchronize_session=False)
        db.query(ProcessMaster).filter_by(id=old.id).delete(synchronize_session=False)
        db.expunge(old)
        # the version keeps growing, so open screens see the change and reload
        m = ProcessMaster(project_id=project_id, version=base_version + 1, template_name=t.name, template_version=t.version,
                          iodb_sha256=a.sha256)
        db.add(m)
        db.flush()
        _write_iodb(db, m, a, t, filename, user, "start afresh", base_version, {"removed": removed, "total": len(a.instruments)})
        db.commit()
    except IntegrityError:
        db.rollback()
        raise ProcessDbError("Someone else changed the Master Process DB meanwhile. Nothing was removed: check it again.", 409)
    except Exception:
        db.rollback()
        raise
    return {"removed": removed, "instruments": len(a.instruments), "version": get_master(db, project_id).version,
            "message": f"The Master Process DB was built afresh from {filename}: {len(a.instruments)} instruments. Removed "
                       f"{removed['instruments']} instruments, {removed['values']} process values and {removed['history']} history entries."}


def _claim(db: Session, master: ProcessMaster, base_version: int) -> None:
    """Take the next version in this transaction; a concurrent change makes this fail and nothing is written."""
    changed = db.query(ProcessMaster).filter(ProcessMaster.id == master.id, ProcessMaster.version == base_version) \
                .update({ProcessMaster.version: base_version + 1}, synchronize_session=False)
    if changed != 1:
        raise ProcessDbError("Someone else changed the Master Process DB meanwhile. Nothing was written: review the changes again.", 409)
    db.expire(master, ["version"])


# ── consolidation ─────────────────────────────────────────────────────────────────────────────────────────────
def consolidation_preview(db: Session, project_id: str, uploads: list, t: Template, user: str) -> dict:
    """uploads = [(file name, bytes)]. Each file is checked on its own; the readable ones are compared with the master."""
    m = require_master(db, project_id)
    if m.template_version != t.version:
        raise ProcessDbError("The Process DB template has changed since the master was synchronised. Synchronise the IODB again first.", 409)
    applied_before: dict = {}
    for b in db.query(ProcessBatch).filter_by(master_id=m.id, kind="consolidation", status="applied").all():
        for f in json.loads(b.files_json):
            applied_before.setdefault(f["sha256"], (b.id, f["file"]))
    parsed, files, hashes = [], [], {}
    for name, data in uploads:
        sha = hashlib.sha256(data).hexdigest()
        info = {"file": name, "sha256": sha, "valid": False, "error": "", "note": ""}
        if sha in hashes:
            info["error"] = f"Same content as '{hashes[sha]}': read once."
        else:
            try:
                f = W.read_completed(data, name, t)
                owner = (f.get("meta") or {}).get("project")
                if owner and owner != project_id:
                    raise W.WorkbookError(f"This requisition was generated for project '{owner}', not for '{project_id}'.")
                if any(p["file"] == name for p in parsed):
                    f["file"] = f"{name} ({len(parsed) + 1})"
                info.update(valid=True, file=f["file"])
                parsed.append(f)
                hashes[sha] = name
                if sha in applied_before:
                    info["note"] = f"This file content was consolidated before (batch {applied_before[sha][0]})."
            except W.WorkbookError as exc:
                info["error"] = str(exc)
        files.append(info)
    if not parsed:
        raise ProcessDbError("No uploaded file could be read. " + " ".join(f"{f['file']}: {f['error']}" for f in files))
    master = snapshot(db, m)
    preview = C.propose(t, master, json.loads(m.excluded_json), parsed)
    preview["restated"] = C.restated_values(master, parsed)
    batch = ProcessBatch(master_id=m.id, base_version=m.version, iodb_sha256=m.iodb_sha256, template_version=t.version,
                         files_json=_j(files), data_json=_j(preview), created_by=user)
    # an unfinished earlier preview of this user is superseded
    db.query(ProcessBatch).filter_by(master_id=m.id, kind="consolidation", status="preview", created_by=user).delete()
    db.add(batch)
    db.commit()
    return public_preview(batch)


def public_preview(batch: ProcessBatch) -> dict:
    data = json.loads(batch.data_json)
    data.pop("restated", None)
    reports = {r["file"]: r for r in data.pop("files")}
    files = [{**f, **(reports.get(f["file"], {}) if f["valid"] else {})} for f in json.loads(batch.files_json)]
    return {"batch_id": batch.id, "base_version": batch.base_version, "status": batch.status, **data, "files": files}


def apply_batch(db: Session, project_id: str, batch_id: int, decisions: dict, t: Template, user: str) -> dict:
    m = require_master(db, project_id)
    batch = db.get(ProcessBatch, batch_id)
    if batch is None or batch.master_id != m.id or batch.kind != "consolidation" or batch.created_by != user:
        raise ProcessDbError("This consolidation preview does not exist for you in this project.", 404)
    if batch.status != "preview":
        raise ProcessDbError("This preview has already been consolidated.", 409)
    if (m.version, m.iodb_sha256, t.version) != (batch.base_version, batch.iodb_sha256, batch.template_version):
        raise ProcessDbError("The Master Process DB, the IODB or the template changed since this preview. Validate the files again.", 409)
    preview = json.loads(batch.data_json)
    master = snapshot(db, m)
    try:
        chosen = C.resolve(preview, decisions)
    except ValueError as exc:
        raise ProcessDbError(str(exc))
    problems = C.unit_problems(t, master, preview, chosen)
    if problems:
        raise ProcessDbError("Nothing was consolidated. " + " ".join(sorted(set(problems))[:8]))
    now = datetime.utcnow()
    accepted, unresolved, updated = 0, 0, set()
    try:
        if any(o is not None for _, o in chosen):
            _claim(db, m, batch.base_version)
        stored = _values(db, m.id)
        for item, option in chosen:
            inst = master[item["tag_key"]]
            previous = inst["values"].get(item["field"])
            if option is None:
                conflict = item["kind"] == "conflict"
                unresolved += conflict
                for o in item["options"]:
                    db.add(_history(m, batch, item, previous, o, "unresolved conflict" if conflict else "retained", user, now))
                continue
            row = stored.get(inst["id"], {}).get(item["field"])
            if row is None:
                row = ProcessValue(instrument_id=inst["id"], field=item["field"])
                db.add(row)
            row.value_json = _j(option["value"])
            row.source_file, row.source_sheet, row.source_row = option["file"], option["sheet"], option["row"]
            row.source_revision, row.batch_id, row.updated_by, row.updated_at = option.get("revision") or "", batch.id, user, now
            db.add(_history(m, batch, item, previous, option, "accepted", user, now))
            accepted += 1
            updated.add(inst["id"])
        result = {"accepted_values": accepted, "updated_instruments": len(updated), "unresolved_conflicts": unresolved,
                  "retained": sum(1 for _, o in chosen if o is None)}
        batch.status, batch.applied_at, batch.result_json = "applied", now, _j(result)
        db.commit()
    except Exception:
        db.rollback()
        raise
    return {**result, "batch_id": batch.id, "version": get_master(db, project_id).version}


def _history(m, batch, item, previous, option, action, user, now) -> ProcessHistory:
    return ProcessHistory(master_id=m.id, batch_id=batch.id, tag=item["tag"], field=item["field"],
                          previous_json=None if previous is None else _j(previous), new_json=_j(option["value"]), action=action,
                          source_file=option["file"], source_sheet=option["sheet"], source_row=option["row"],
                          source_revision=option.get("revision") or "", uploaded_at=batch.created_at, by=user, at=now)


def history(db: Session, project_id: str, tag: str = "", field: str = "", limit: int = 200) -> dict:
    m = require_master(db, project_id)
    q = db.query(ProcessHistory).filter_by(master_id=m.id)
    if tag.strip():
        q = q.filter(ProcessHistory.tag.ilike(f"%{tag.strip()}%"))
    if field.strip():
        q = q.filter(ProcessHistory.field == field.strip())
    rows = q.order_by(ProcessHistory.id.desc()).limit(limit).all()
    load = lambda s: None if s is None else json.loads(s)
    batches = db.query(ProcessBatch).filter_by(master_id=m.id, status="applied").order_by(ProcessBatch.id.desc()).limit(50).all()
    return {"entries": [{"batch_id": r.batch_id, "tag": r.tag, "field": r.field, "previous": load(r.previous_json), "new": load(r.new_json),
                         "action": r.action, "file": r.source_file, "sheet": r.source_sheet, "row": r.source_row,
                         "revision": r.source_revision, "uploaded_at": r.uploaded_at.isoformat() + "Z" if r.uploaded_at else None,
                         "by": r.by, "at": r.at.isoformat() + "Z"} for r in rows],
            "batches": [{"id": b.id, "kind": b.kind, "by": b.created_by, "at": (b.applied_at or b.created_at).isoformat() + "Z",
                         "files": [f["file"] for f in json.loads(b.files_json) if f.get("valid", True)],
                         "result": json.loads(b.result_json) if b.result_json else None} for b in batches]}


# ── density unit correction ───────────────────────────────────────────────────────────────────────────────────
def convert_density_unit(db: Session, user: str, apply: bool = True) -> dict:
    """
    One-time correction of the values saved under "DENSITY (kg/cm3)": they move to "DENSITY (kg/m3)" multiplied by 1,000,000,
    with the old and the new value in the history. A value that cannot be kg/cm3, or whose instrument already has a kg/m3
    value, is left as it is and counted. Running it again changes nothing. `apply` False only reports.
    """
    found = db.query(ProcessValue, ProcessInstrument).join(ProcessInstrument, ProcessInstrument.id == ProcessValue.instrument_id) \
              .filter(ProcessValue.field == OLD_DENSITY).order_by(ProcessValue.id).all()
    taken = {v.instrument_id for v in db.query(ProcessValue).filter(ProcessValue.field == NEW_DENSITY).all()}
    plan: dict = {}
    skipped = []
    for row, instrument in found:
        new, ok = density_from_kg_cm3(json.loads(row.value_json))
        if not ok or row.instrument_id in taken:
            skipped.append(json.loads(row.value_json))
            continue
        plan.setdefault(instrument.master_id, []).append((row, instrument, new))
    changes = [(json.loads(row.value_json), new) for items in plan.values() for row, _, new in items]
    result = {"found": len(found), "converted": len(changes), "skipped": skipped, "changes": changes, "applied": False}
    if not apply or not plan:
        return result
    now = datetime.utcnow()
    try:
        for master_id, items in plan.items():
            m = db.get(ProcessMaster, master_id)
            base = m.version
            _claim(db, m, base)                                              # earlier previews of this master become stale
            batch = ProcessBatch(master_id=master_id, kind="unit conversion", status="applied", base_version=base,
                                 iodb_sha256=m.iodb_sha256, template_version=m.template_version,
                                 result_json=_j({"converted": len(items)}), created_by=user, applied_at=now)
            db.add(batch)
            db.flush()
            for row, instrument, new in items:
                db.add(ProcessHistory(master_id=master_id, batch_id=batch.id, tag=instrument.tag, field=NEW_DENSITY,
                                      previous_json=row.value_json, new_json=_j(new), action="unit converted",
                                      source_file=row.source_file, source_sheet=row.source_sheet, source_row=row.source_row,
                                      source_revision=row.source_revision, uploaded_at=None, by=user, at=now))
                row.field, row.value_json, row.updated_by, row.updated_at = NEW_DENSITY, _j(new), user, now
        db.commit()
    except Exception:
        db.rollback()
        raise
    return {**result, "applied": True}


# ── view and export ───────────────────────────────────────────────────────────────────────────────────────────
def view(db: Session, project_id: str, t: Template, search: str = "", name: str = "", measuring: str = "", profile: str = "",
         coverage: str = "", page: int = 1, size: int = 25) -> dict:
    m = require_master(db, project_id)
    items = _instruments(db, m.id)
    values = _values(db, m.id)
    std = {i.id: json.loads(i.standard_json) for i in items}
    held = {i.id: {f: json.loads(v.value_json) for f, v in values.get(i.id, {}).items()} for i in items}
    cover = {i.id: C.coverage(t, i.profile_key, held[i.id]) for i in items}
    h_name, h_meas = t.standard[7], t.standard[8]
    facets = {"names": sorted({std[i.id].get(h_name, "") for i in items} - {""}),
              "measuring": sorted({std[i.id].get(h_meas, "") for i in items} - {""}),
              "profiles": [{"key": k, "label": p.label} for k, p in t.profiles.items() if any(i.profile_key == k for i in items)]}
    wanted = search.strip().casefold()
    shown = [i for i in items
             if (not wanted or wanted in i.tag_key) and (not name or std[i.id].get(h_name) == name)
             and (not measuring or std[i.id].get(h_meas) == measuring)
             and (not profile or (i.profile_key or "none") == profile) and (not coverage or cover[i.id]["status"] == coverage)]
    size = max(1, min(size, 100))
    pages = max(1, -(-len(shown) // size))
    page = max(1, min(page, pages))
    part = shown[(page - 1) * size: page * size]
    if profile and profile in t.profiles:
        columns = t.profiles[profile].fields
    else:
        columns = t.ordered({f for i in shown for f in held[i.id]})
    rows = []
    for n, i in enumerate(part, (page - 1) * size + 1):
        mapped = set(t.profiles[i.profile_key].fields) if i.profile_key in t.profiles else set()
        rows.append({"s_no": n, "tag": i.tag, "standard": std[i.id], "profile": i.profile_key, "type": i.type_label, "flag": i.review_flag,
                     "coverage": cover[i.id], "values": held[i.id], "applicable": [c for c in columns if c in mapped],
                     "sources": {f: f"{v.source_file}, row {v.source_row}, {v.updated_by}, {v.updated_at:%d.%m.%Y %H:%M} UTC"
                                 for f, v in values.get(i.id, {}).items()}})
    return {"total": len(shown), "page": page, "pages": pages, "columns": columns, "rows": rows, "facets": facets, "version": m.version}


def mark_reviewed(db: Session, project_id: str, tag: str) -> None:
    m = require_master(db, project_id)
    row = db.query(ProcessInstrument).filter_by(master_id=m.id, tag_key=C.tag_key(tag), current=True).first()
    if row is None:
        raise ProcessDbError("The tag is not in the current Master Process DB.", 404)
    row.review_flag = None
    db.commit()


def export(db: Session, project_id: str, t: Template) -> tuple[bytes, str, int]:
    """The complete current Master Process DB from the committed data: (workbook, file name, instruments)."""
    m = require_master(db, project_id)
    rows = []
    for n, entry in enumerate(snapshot(db, m).values(), 1):
        row = {t.standard[0]: n}
        row.update(entry["standard"])
        row.update({f: v for f, v in entry["values"].items() if t.heading(f)})
        rows.append(row)
    data = W.build(t, t.headings, rows, meta={"kind": "master", "template": t.version, "project": project_id, "version": str(m.version)})
    return data, f"Process_DB_Master_{W.slug(project_id)}_v{m.version}.xlsx", len(rows)
