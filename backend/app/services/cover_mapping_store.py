"""Save and find the cell mappings of a project's cover sheet templates (models/cover_mapping.py)."""
from __future__ import annotations

import hashlib
import json
from datetime import datetime

from sqlalchemy.orm import Session

from ..models.cover_mapping import CoverMappingConfig

WORKFLOWS = ("template", "builder")
MAX_BYTES = 400 * 1024
_KEYS = {"sheet": str, "fields": dict, "custom": list, "values": dict}


def fingerprint(template: bytes) -> str:
    return hashlib.sha256(template).hexdigest()


def save(db: Session, project_id: str, workflow: str, template: bytes, name: str, config: dict, user: str) -> CoverMappingConfig:
    if workflow not in WORKFLOWS:
        raise ValueError("Unknown cover sheet workflow.")
    clean = {}
    for key, kind in _KEYS.items():
        value = config.get(key, kind())
        if not isinstance(value, kind):
            raise ValueError(f"The mapping configuration is not readable ({key}).")
        clean[key] = value
    text = json.dumps(clean)
    if len(text.encode()) > MAX_BYTES:
        raise ValueError("The mapping configuration is too large to save.")
    sha = fingerprint(template)
    row = db.query(CoverMappingConfig).filter_by(project_id=project_id, workflow=workflow, template_sha256=sha).first()
    if row is None:
        row = CoverMappingConfig(project_id=project_id, workflow=workflow, template_sha256=sha)
        db.add(row)
    row.template_name, row.config_json = name[:255], text
    row.updated_by, row.updated_at = user, datetime.utcnow()
    db.commit()
    return row


def find(db: Session, project_id: str, workflow: str, template: bytes, name: str) -> dict | None:
    """The mapping of exactly this file, else the newest one saved under the same file name (match "name": to be checked)."""
    base = db.query(CoverMappingConfig).filter_by(project_id=project_id, workflow=workflow)
    row, match = base.filter_by(template_sha256=fingerprint(template)).first(), "file"
    if row is None:
        row, match = base.filter_by(template_name=name[:255]).order_by(CoverMappingConfig.updated_at.desc()).first(), "name"
    if row is None:
        return None
    return {**json.loads(row.config_json), "match": match, "template_name": row.template_name, "updated_by": row.updated_by,
            "updated_at": row.updated_at.isoformat() + "Z"}
