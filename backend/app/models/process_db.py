"""
Master Process DB (one per project) - Process Data Management.

Process values are stored one row per instrument and master column heading, so a template revision that adds columns needs no
database change. Retired instruments and their values are kept. Only new tables: nothing existing is altered.
"""
from datetime import datetime

from sqlalchemy import Boolean, Column, DateTime, Integer, String, Text, UniqueConstraint

from ..auth.models import Base


class ProcessMaster(Base):
    __tablename__ = "process_masters"
    id               = Column(Integer, primary_key=True, index=True)
    project_id       = Column(String, unique=True, index=True, nullable=False)
    version          = Column(Integer, nullable=False, default=0)          # grows with every committed change (stale previews are refused)
    template_name    = Column(String, nullable=False)
    template_version = Column(String, nullable=False)
    iodb_sha256      = Column(String, nullable=False)
    iodb_filename    = Column(String, nullable=False, default="")
    excluded_json    = Column(Text, nullable=False, default="{}")           # IODB tags that are not current physical instruments, with why
    synced_by        = Column(String, nullable=True)
    synced_at        = Column(DateTime, default=datetime.utcnow)


class ProcessInstrument(Base):
    __tablename__ = "process_instruments"
    __table_args__ = (UniqueConstraint("master_id", "tag_key", name="uq_process_instrument"),)
    id             = Column(Integer, primary_key=True, index=True)
    master_id      = Column(Integer, index=True, nullable=False)
    tag_key        = Column(String, nullable=False)
    tag            = Column(String, nullable=False)
    position       = Column(Integer, nullable=False, default=0)
    current        = Column(Boolean, nullable=False, default=True)
    retired_reason = Column(String, nullable=True)
    standard_json  = Column(Text, nullable=False, default="{}")
    type_label     = Column(String, nullable=False, default="")
    profile_key    = Column(String, nullable=True)
    review_flag    = Column(Text, nullable=True)                            # e.g. the instrument type changed while data exists
    updated_at     = Column(DateTime, default=datetime.utcnow)


class ProcessValue(Base):
    __tablename__ = "process_values"
    __table_args__ = (UniqueConstraint("instrument_id", "field", name="uq_process_value"),)
    id              = Column(Integer, primary_key=True, index=True)
    instrument_id   = Column(Integer, index=True, nullable=False)
    field           = Column(String, nullable=False)                        # exact master column heading
    value_json      = Column(Text, nullable=False)
    source_file     = Column(String, nullable=True)
    source_sheet    = Column(String, nullable=True)
    source_row      = Column(Integer, nullable=True)
    source_revision = Column(String, nullable=True)
    batch_id        = Column(Integer, nullable=True)
    updated_by      = Column(String, nullable=True)
    updated_at      = Column(DateTime, default=datetime.utcnow)


class ProcessBatch(Base):
    """One consolidation (its preview first) or one IODB synchronisation."""
    __tablename__ = "process_batches"
    id               = Column(Integer, primary_key=True, index=True)
    master_id        = Column(Integer, index=True, nullable=False)
    kind             = Column(String, nullable=False, default="consolidation")    # consolidation | iodb sync
    status           = Column(String, nullable=False, default="preview")          # preview | applied
    base_version     = Column(Integer, nullable=False)
    iodb_sha256      = Column(String, nullable=False, default="")
    template_version = Column(String, nullable=False, default="")
    files_json       = Column(Text, nullable=False, default="[]")
    data_json        = Column(Text, nullable=False, default="{}")
    result_json      = Column(Text, nullable=True)
    created_by       = Column(String, nullable=False)
    created_at       = Column(DateTime, default=datetime.utcnow)
    applied_at       = Column(DateTime, nullable=True)


class ProcessHistory(Base):
    __tablename__ = "process_history"
    id              = Column(Integer, primary_key=True, index=True)
    master_id       = Column(Integer, index=True, nullable=False)
    batch_id        = Column(Integer, index=True, nullable=False)
    tag             = Column(String, nullable=False)
    field           = Column(String, nullable=False)
    previous_json   = Column(Text, nullable=True)
    new_json        = Column(Text, nullable=True)
    action          = Column(String, nullable=False)                        # accepted | retained | unresolved conflict
    source_file     = Column(String, nullable=True)
    source_sheet    = Column(String, nullable=True)
    source_row      = Column(Integer, nullable=True)
    source_revision = Column(String, nullable=True)
    uploaded_at     = Column(DateTime, nullable=True)
    by              = Column(String, nullable=False)
    at              = Column(DateTime, default=datetime.utcnow)
