"""
Which Process DB is active in a project, where it came from and who last changed it. Used by every operation that changes a
database; nothing here commits - the caller's transaction does.
"""
from __future__ import annotations

import json
import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy.orm import Session

from ..models.document_registry import DocumentAuditLog
from ..models.process_db import ProcessBatch, ProcessContext, ProcessMaster


def context(db: Session, project_id: str) -> Optional[ProcessContext]:
    return db.query(ProcessContext).filter_by(project_id=project_id).first()


def _ensure(db: Session, project_id: str) -> ProcessContext:
    c = context(db, project_id)
    if c is None:
        c = ProcessContext(project_id=project_id, last_version=0)
        db.add(c)
        db.flush()
    return c


def token(db: Session, project_id: str) -> int:
    """The version a change must be based on: the active database's, or - with none - the last one that was ever used."""
    m = db.query(ProcessMaster).filter_by(project_id=project_id).first()
    if m is not None:
        return m.version
    c = context(db, project_id)
    return c.last_version if c else 0


def activate(db: Session, project_id: str, source_type: str, filename: str, sha256: str, user: str) -> str:
    c = _ensure(db, project_id)
    now = datetime.utcnow()
    c.database_uid, c.source_type, c.source_filename, c.source_sha256 = uuid.uuid4().hex, source_type, filename, sha256
    c.created_at = c.updated_at = now
    c.created_by = c.updated_by = user
    db.flush()
    return c.database_uid


def deactivate(db: Session, project_id: str, last_version: int) -> None:
    c = _ensure(db, project_id)
    c.last_version = max(c.last_version or 0, last_version)
    c.database_uid = c.source_type = c.source_filename = c.source_sha256 = None
    c.created_at = c.created_by = c.updated_at = c.updated_by = None
    db.flush()


def touch(db: Session, project_id: str, user: str) -> None:
    c = _ensure(db, project_id)
    c.updated_at, c.updated_by = datetime.utcnow(), user
    if c.database_uid is None:                  # a database made before these records existed gets an identity now
        c.database_uid, c.source_type = uuid.uuid4().hex, "iodb"


def describe(db: Session, m: ProcessMaster) -> dict:
    """The active database's metadata. Databases made before it was recorded are described from what they hold."""
    c = context(db, m.project_id)
    known = c is not None and c.database_uid is not None
    last = db.query(ProcessBatch).filter_by(master_id=m.id, status="applied").order_by(ProcessBatch.id.desc()).first()
    updated_at = (c.updated_at if known and c.updated_at else None) or (last.applied_at if last else None) or m.synced_at
    updated_by = (c.updated_by if known and c.updated_by else None) or (last.created_by if last else None) or m.synced_by
    return {"id": c.database_uid if known else f"master-{m.id}",
            "source_type": (c.source_type if known else None) or "iodb",
            "source_filename": (c.source_filename if known else None) or m.iodb_filename,
            "created_at": c.created_at.isoformat() + "Z" if known and c.created_at else None,
            "created_by": c.created_by if known else None,
            "updated_at": updated_at.isoformat() + "Z" if updated_at else None, "updated_by": updated_by,
            "schema_version": m.template_version}


def audit(db: Session, project_id: str, action: str, actor: str, **details) -> None:
    """Lifecycle events in the project's audit log: names and counts only, never process values."""
    c = context(db, project_id)
    if c is not None and c.database_uid:
        details.setdefault("database", c.database_uid)
    db.add(DocumentAuditLog(project_id=project_id, module="process_db", action=action, actor=actor,
                            details=json.dumps(details, default=str)))
