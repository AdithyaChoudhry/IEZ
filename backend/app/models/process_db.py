"""
Master Process DB (one per project) - Process Data Management.

Process values are stored one row per instrument and master column heading, so a template revision that adds columns needs no
database change. Retired instruments and their values are kept. Only new tables: nothing existing is altered.
"""
from datetime import datetime

from sqlalchemy import Boolean, Column, DateTime, Integer, LargeBinary, String, Text, UniqueConstraint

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


# ── database lifecycle (new tables only) ──────────────────────────────────────────────────────────────────────
class ProcessContext(Base):
    """One row per project: which database is active, where it came from, and the highest version ever used."""
    __tablename__ = "process_contexts"
    id              = Column(Integer, primary_key=True, index=True)
    project_id      = Column(String, unique=True, index=True, nullable=False)
    last_version    = Column(Integer, nullable=False, default=0)            # versions never restart: stale requests stay stale
    database_uid    = Column(String, nullable=True)                         # None while no database is active
    source_type     = Column(String, nullable=True)                         # iodb | process_db
    source_filename = Column(String, nullable=True)
    source_sha256   = Column(String, nullable=True)
    created_at      = Column(DateTime, nullable=True)
    created_by      = Column(String, nullable=True)
    updated_at      = Column(DateTime, nullable=True)
    updated_by      = Column(String, nullable=True)


class ProcessSourceFile(Base):
    """The Process DB workbook a database was restored from, exactly as uploaded."""
    __tablename__ = "process_source_files"
    id           = Column(Integer, primary_key=True, index=True)
    project_id   = Column(String, index=True, nullable=False)
    database_uid = Column(String, index=True, nullable=False)
    filename     = Column(String, nullable=False)
    sha256       = Column(String, nullable=False)
    content      = Column(LargeBinary, nullable=False)
    uploaded_by  = Column(String, nullable=False)
    uploaded_at  = Column(DateTime, default=datetime.utcnow)


class ProcessArchive(Base):
    """A database that was reset or replaced: instruments, values, history and batches (gzipped JSON). Never active again."""
    __tablename__ = "process_archives"
    id              = Column(Integer, primary_key=True, index=True)
    project_id      = Column(String, index=True, nullable=False)
    database_uid    = Column(String, nullable=True)
    reason          = Column(String, nullable=False)                        # reset | replaced
    version         = Column(Integer, nullable=False)
    source_type     = Column(String, nullable=True)
    source_filename = Column(String, nullable=True)
    instruments     = Column(Integer, nullable=False, default=0)
    values          = Column("value_count", Integer, nullable=False, default=0)
    data            = Column(LargeBinary, nullable=False)
    archived_by     = Column(String, nullable=False)
    archived_at     = Column(DateTime, default=datetime.utcnow)
