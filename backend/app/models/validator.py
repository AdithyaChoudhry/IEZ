"""
Pydantic models for IODB Validator module.
"""
from pydantic import BaseModel, Field
from typing import Optional, List, Dict, Any


class ValidationErrorDetail(BaseModel):
    """Individual validation error."""
    row: int
    sno: str
    tag: str
    column: str
    cell: str
    message: str
    rule: int | str
    rule_name: Optional[str] = None
    rule_type: Optional[str] = None
    source: Optional[str] = None
    severity: Optional[str] = None


class ValidationRequest(BaseModel):
    """Request to validate an IODB file."""
    auto_correct_spelling: bool = False


class ValidationResponse(BaseModel):
    """Response from validation."""
    errors: List[ValidationErrorDetail]
    error_count: int
    errors_truncated: bool = False
    has_error_log: bool
    has_highlighted: bool
    has_tba: bool
    message: Optional[str] = None
    profile: Optional[Dict[str, Any]] = None
    severity_counts: Optional[Dict[str, int]] = None


class ValidationJobResponse(BaseModel):
    """Response when a validation job is kicked off."""
    job_id: str
    status: str


class ValidationStatusResponse(BaseModel):
    """Status/result of an in-progress or completed validation job."""
    job_id: str
    status: str  # "processing" | "done" | "error"
    result: Optional[ValidationResponse] = None
    error: Optional[str] = None


class DynamicRuleCondition(BaseModel):
    """Single condition in a dynamic rule."""
    column: str
    operator: str
    value: str
    logical_operator: str = "AND"
    compare_to: str = Field(default="value", pattern="^(value|column)$")   # COMPARE rules: value is a typed value or a column name


class DynamicRuleCreate(BaseModel):
    """Create a new dynamic rule."""
    name: str = Field(..., min_length=1, max_length=200)
    rule_type: str = Field(..., pattern="^(COLUMN|ROW|DUPLICATE|COMPARE)$")
    conditions: List[DynamicRuleCondition]
    when: List[DynamicRuleCondition] = []
    when_match: str = Field(default="all", pattern="^(all|any)$")
    match: str = Field(default="all", pattern="^(all|any)$")
    target_column: Optional[str] = None
    error_message: str = Field(..., min_length=1, max_length=500)
    case_sensitive: bool = False
    priority: int = Field(default=100, ge=1, le=999)
    is_active: bool = True


class DynamicRuleUpdate(BaseModel):
    """Update an existing dynamic rule."""
    name: Optional[str] = Field(None, min_length=1, max_length=200)
    rule_type: Optional[str] = Field(None, pattern="^(COLUMN|ROW|DUPLICATE|COMPARE)$")
    conditions: Optional[List[DynamicRuleCondition]] = None
    when: Optional[List[DynamicRuleCondition]] = None
    when_match: Optional[str] = Field(None, pattern="^(all|any)$")
    match: Optional[str] = Field(None, pattern="^(all|any)$")
    target_column: Optional[str] = None
    error_message: Optional[str] = Field(None, min_length=1, max_length=500)
    case_sensitive: Optional[bool] = None
    priority: Optional[int] = Field(None, ge=1, le=999)
    is_active: Optional[bool] = None


class DynamicRuleResponse(BaseModel):
    """Dynamic rule response."""
    id: str
    name: str
    rule_type: str
    conditions: List[Dict[str, Any]]
    when: List[Dict[str, Any]] = []
    when_match: str = "all"
    match: str = "all"
    target_column: Optional[str]
    error_message: str
    case_sensitive: bool
    priority: int
    is_active: bool

    class Config:
        from_attributes = True
