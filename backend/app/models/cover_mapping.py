"""
Saved cell mappings of an uploaded cover sheet template (Cover Sheet Generator).

One record per (project, workflow, template file): the standard field mapping, the custom mappings and the entered values.
The template itself is not stored; it is recognised by the fingerprint of its bytes when it is uploaded again. Only adds a table.
"""
from datetime import datetime

from sqlalchemy import Column, DateTime, Integer, String, Text, UniqueConstraint

from ..auth.models import Base


class CoverMappingConfig(Base):
    __tablename__ = "cover_mapping_configs"
    __table_args__ = (UniqueConstraint("project_id", "workflow", "template_sha256", name="uq_cover_mapping"),)

    id = Column(Integer, primary_key=True, index=True)
    project_id = Column(String, index=True, nullable=False)
    workflow = Column(String, nullable=False)              # "template" | "builder" - their standard field names differ
    template_sha256 = Column(String, nullable=False)
    template_name = Column(String, nullable=False)
    config_json = Column(Text, nullable=False)             # {"sheet", "fields", "custom", "values"}
    updated_by = Column(String, nullable=True)
    updated_at = Column(DateTime, default=datetime.utcnow)
