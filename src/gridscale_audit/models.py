"""Pydantic v2 models for the GridScale AI campaign audit.

GridScale AI and all franchise brands are fictional entities used with synthetic data.
"""

from __future__ import annotations

from datetime import date
from enum import Enum
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field


class Severity(str, Enum):
    CRITICAL = "CRITICAL"
    WARNING = "WARNING"
    OK = "OK"


SEVERITY_ORDER = {Severity.CRITICAL: 0, Severity.WARNING: 1, Severity.OK: 2}


class LocationConfig(BaseModel):
    """One row of location_config.csv (one franchise location)."""

    model_config = ConfigDict(frozen=True)

    location_id: str
    location_name: str
    brand: str
    monthly_budget_target: float = Field(ge=0)
    requires_call_tracking: bool
    call_tracking_active: bool
    campaign_status: str
    configured_radius_miles: float = Field(ge=0)
    max_allowed_radius_miles: float = Field(ge=0)


class CampaignRow(BaseModel):
    """One cleaned ad-platform row (Google Ads, Meta Ads or LinkedIn Ads)."""

    model_config = ConfigDict(frozen=True)

    date: date
    location_id: str
    brand: str
    channel: str
    campaign_id: str
    campaign_name: str = ""
    campaign_status: str = "UNKNOWN"
    utm_campaign: Optional[str] = None
    spend: float = Field(ge=0)
    impressions: int = Field(ge=0, default=0)
    clicks: int = Field(ge=0, default=0)
    conversions: float = Field(ge=0, default=0)


class CallRow(BaseModel):
    """One cleaned call-tracking row (calls per location per day)."""

    model_config = ConfigDict(frozen=True)

    date: date
    location_id: str
    brand: str
    channel: str
    campaign_id: str
    tracked_calls: int = Field(ge=0)


class DataQualityIssue(BaseModel):
    """An AUDIT_DATA_QUALITY log entry produced by cleaning."""

    code: Literal["AUDIT_DATA_QUALITY"] = "AUDIT_DATA_QUALITY"
    severity: Severity = Severity.WARNING
    source_file: str
    message: str
    count: int = Field(ge=1)


class AuditFlag(BaseModel):
    """A single flagged location/rule combination."""

    brand: str
    location_id: str
    location_name: str = ""
    rule_code: str
    category: Literal["AUDIT", "ANOMALY"]
    severity: Severity
    metric_name: str
    metric_value: Optional[float] = None
    threshold: str
    details: str
    recommended_action: str


class LocationMetrics(BaseModel):
    """Per-location rollup for the reporting window."""

    location_id: str
    location_name: str
    brand: str
    spend: float
    budget_prorated: float
    pacing_pct: Optional[float] = None
    clicks: int
    conversions: float
    calls: int
    cpc: Optional[float] = None
    cpa: Optional[float] = None


class BrandAuditReport(BaseModel):
    """Everything the UI and Excel tracker need for one brand."""

    brand: str
    window_start: date
    window_end: date
    window_days: int
    flags: list[AuditFlag]
    metrics: list[LocationMetrics]
    data_quality: list[DataQualityIssue]
    total_spend: float
    total_clicks: int
    total_conversions: float
    total_calls: int
    critical_count: int
    warning_count: int
    takeaway: Optional[str] = None
    takeaway_mode: Optional[Literal["offline", "gemini"]] = None
