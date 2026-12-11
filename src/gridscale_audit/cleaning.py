"""Ingestion and cleaning of multi-location campaign exports.

Steps (all deterministic):
1. Read each CSV as text (no implicit NA conversion).
2. Normalize location_id (strip + uppercase) and channel (upper, spaces/hyphens -> underscore).
3. Remove exact key duplicates (date, location_id, channel, campaign_id) and log AUDIT_DATA_QUALITY.
4. Fill blank numeric values with 0 and log AUDIT_DATA_QUALITY.
5. Reject invalid rows (negative spend/clicks/calls/conversions, unparseable dates, unknown
   location ids) into `rejected` and log AUDIT_DATA_QUALITY.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any, Optional

import pandas as pd
from pydantic import ValidationError

from .models import CallRow, CampaignRow, DataQualityIssue, LocationConfig, Severity

AD_FILES = {
    "google_ads.csv": "GOOGLE_ADS",
    "meta_ads.csv": "META_ADS",
    "linkedin_ads.csv": "LINKEDIN_ADS",
}
CALL_FILE = "call_tracking.csv"
CONFIG_FILE = "location_config.csv"
DEDUP_KEY = ["date", "location_id", "channel", "campaign_id"]
AD_NUMERIC = ["spend", "impressions", "clicks", "conversions"]


@dataclass
class BrandData:
    """Cleaned data for one brand folder."""

    folder: Path
    brand: str
    configs: list[LocationConfig] = field(default_factory=list)
    campaigns: list[CampaignRow] = field(default_factory=list)
    calls: list[CallRow] = field(default_factory=list)
    data_quality: list[DataQualityIssue] = field(default_factory=list)
    rejected: list[dict[str, Any]] = field(default_factory=list)

    @property
    def config_by_id(self) -> dict[str, LocationConfig]:
        return {c.location_id: c for c in self.configs}


# ---------------------------------------------------------------- normalizers
def normalize_location_id(value: Any) -> str:
    return "" if value is None else str(value).strip().upper()


def normalize_channel(value: Any) -> str:
    text = "" if value is None else str(value).strip().upper()
    return text.replace(" ", "_").replace("-", "_")


def parse_bool(value: Any) -> bool:
    return str(value).strip().upper() in {"TRUE", "1", "YES", "Y"}


def _blank(value: Any) -> bool:
    return value is None or (isinstance(value, float) and pd.isna(value)) or str(value).strip() == ""


def _to_float(value: Any) -> Optional[float]:
    """Return a float, 0.0 for blank, or None if the text is not numeric."""
    if _blank(value):
        return 0.0
    try:
        return float(str(value).strip().replace(",", "").replace("$", ""))
    except ValueError:
        return None


def _to_date(value: Any) -> Optional[date]:
    try:
        return pd.to_datetime(str(value).strip(), format="%Y-%m-%d").date()
    except (ValueError, TypeError):
        return None


# ---------------------------------------------------------------- helpers
def read_csv_text(path: Path) -> pd.DataFrame:
    """Read a CSV keeping every cell as text so cleaning decides what blank/NA means."""
    df = pd.read_csv(path, dtype=str, keep_default_na=False)
    df.columns = [c.strip().lower() for c in df.columns]
    return df


def deduplicate(df: pd.DataFrame, key: list[str]) -> tuple[pd.DataFrame, int]:
    """Drop duplicate key rows, keeping the first occurrence."""
    before = len(df)
    out = df.drop_duplicates(subset=key, keep="first").reset_index(drop=True)
    return out, before - len(out)


def _issue(source: str, message: str, count: int, severity: Severity = Severity.WARNING) -> DataQualityIssue:
    return DataQualityIssue(source_file=source, message=message, count=count, severity=severity)


# ---------------------------------------------------------------- config
def clean_configs(df: pd.DataFrame, brand_hint: str | None = None) -> tuple[list[LocationConfig], list[dict]]:
    configs: list[LocationConfig] = []
    rejected: list[dict] = []
    for raw in df.to_dict(orient="records"):
        payload = {
            "location_id": normalize_location_id(raw.get("location_id")),
            "location_name": str(raw.get("location_name", "")).strip(),
            "brand": str(raw.get("brand", brand_hint or "")).strip(),
            "monthly_budget_target": _to_float(raw.get("monthly_budget_target")),
            "requires_call_tracking": parse_bool(raw.get("requires_call_tracking")),
            "call_tracking_active": parse_bool(raw.get("call_tracking_active")),
            "campaign_status": str(raw.get("campaign_status", "")).strip().upper() or "UNKNOWN",
            "configured_radius_miles": _to_float(raw.get("configured_radius_miles")),
            "max_allowed_radius_miles": _to_float(raw.get("max_allowed_radius_miles")),
        }
        try:
            configs.append(LocationConfig(**payload))
        except (ValidationError, TypeError) as exc:
            rejected.append({"source_file": CONFIG_FILE, "reason": f"invalid config: {exc.__class__.__name__}", "row": raw})
    return configs, rejected


# ---------------------------------------------------------------- ad platforms
def clean_ad_frame(
    df: pd.DataFrame,
    *,
    channel_default: str,
    source: str,
    known_ids: set[str],
    brand: str,
) -> tuple[list[CampaignRow], list[DataQualityIssue], list[dict]]:
    issues: list[DataQualityIssue] = []
    rejected: list[dict] = []
    if df.empty:
        return [], issues, rejected

    frame = df.copy()
    for col in ["date", "location_id", "channel", "campaign_id", "campaign_name", "campaign_status", "utm_campaign", *AD_NUMERIC]:
        if col not in frame.columns:
            frame[col] = ""
    frame["location_id"] = frame["location_id"].map(normalize_location_id)
    frame["channel"] = frame["channel"].map(normalize_channel).replace("", channel_default)
    frame["campaign_id"] = frame["campaign_id"].astype(str).str.strip()

    frame, removed = deduplicate(frame, DEDUP_KEY)
    if removed:
        issues.append(_issue(source, f"{removed} duplicate row(s) removed (key: {', '.join(DEDUP_KEY)})", removed))

    blank_counts: dict[str, int] = {}
    campaigns: list[CampaignRow] = []
    for raw in frame.to_dict(orient="records"):
        numbers: dict[str, float] = {}
        bad_number = None
        for col in AD_NUMERIC:
            if _blank(raw.get(col)):
                blank_counts[col] = blank_counts.get(col, 0) + 1
            value = _to_float(raw.get(col))
            if value is None:
                bad_number = col
                break
            numbers[col] = value
        parsed_date = _to_date(raw.get("date"))

        reason = None
        if parsed_date is None:
            reason = "unparseable date"
        elif bad_number:
            reason = f"non-numeric {bad_number}"
        elif raw["location_id"] not in known_ids:
            reason = "unknown location_id"
        elif any(numbers[c] < 0 for c in ["spend", "clicks", "conversions"]):
            reason = "negative spend/clicks/conversions"
        if reason:
            rejected.append({"source_file": source, "reason": reason, "row": raw})
            continue

        try:
            campaigns.append(
                CampaignRow(
                    date=parsed_date,
                    location_id=raw["location_id"],
                    brand=brand,
                    channel=raw["channel"],
                    campaign_id=raw["campaign_id"],
                    campaign_name=str(raw.get("campaign_name", "")).strip(),
                    campaign_status=str(raw.get("campaign_status", "")).strip().upper() or "UNKNOWN",
                    utm_campaign=(str(raw.get("utm_campaign", "")).strip() or None),
                    spend=numbers["spend"],
                    impressions=int(numbers["impressions"]),
                    clicks=int(numbers["clicks"]),
                    conversions=numbers["conversions"],
                )
            )
        except ValidationError as exc:
            rejected.append({"source_file": source, "reason": f"validation: {exc.__class__.__name__}", "row": raw})

    for col, count in blank_counts.items():
        issues.append(_issue(source, f"{count} blank '{col}' value(s) filled with 0", count))
    if rejected:
        issues.append(_issue(source, f"{len(rejected)} invalid row(s) rejected", len(rejected)))
    return campaigns, issues, rejected


def clean_call_frame(
    df: pd.DataFrame, *, source: str, known_ids: set[str], brand: str
) -> tuple[list[CallRow], list[DataQualityIssue], list[dict]]:
    issues: list[DataQualityIssue] = []
    rejected: list[dict] = []
    if df.empty:
        return [], issues, rejected
    frame = df.copy()
    for col in ["date", "location_id", "channel", "campaign_id", "tracked_calls"]:
        if col not in frame.columns:
            frame[col] = ""
    frame["location_id"] = frame["location_id"].map(normalize_location_id)
    frame["channel"] = frame["channel"].map(normalize_channel)
    frame["campaign_id"] = frame["campaign_id"].astype(str).str.strip()
    frame, removed = deduplicate(frame, ["date", "location_id", "channel", "campaign_id"])
    if removed:
        issues.append(_issue(source, f"{removed} duplicate row(s) removed", removed))

    blanks = 0
    calls: list[CallRow] = []
    for raw in frame.to_dict(orient="records"):
        if _blank(raw.get("tracked_calls")):
            blanks += 1
        value = _to_float(raw.get("tracked_calls"))
        parsed_date = _to_date(raw.get("date"))
        if parsed_date is None or value is None or raw["location_id"] not in known_ids or value < 0:
            rejected.append({"source_file": source, "reason": "invalid call row", "row": raw})
            continue
        calls.append(
            CallRow(
                date=parsed_date,
                location_id=raw["location_id"],
                brand=brand,
                channel=raw["channel"] or "GOOGLE_ADS",
                campaign_id=raw["campaign_id"],
                tracked_calls=int(value),
            )
        )
    if blanks:
        issues.append(_issue(source, f"{blanks} blank 'tracked_calls' value(s) filled with 0", blanks))
    if rejected:
        issues.append(_issue(source, f"{len(rejected)} invalid row(s) rejected", len(rejected)))
    return calls, issues, rejected


# ---------------------------------------------------------------- folder loader
def load_brand_folder(folder: str | Path) -> BrandData:
    """Load and clean every known CSV in one brand folder."""
    folder = Path(folder)
    config_path = folder / CONFIG_FILE
    if not config_path.exists():
        raise FileNotFoundError(f"{CONFIG_FILE} missing in {folder}")

    raw_config = read_csv_text(config_path)
    brand_name = str(raw_config["brand"].iloc[0]).strip() if "brand" in raw_config and not raw_config.empty else folder.name
    configs, config_rejects = clean_configs(raw_config, brand_hint=brand_name)
    data = BrandData(folder=folder, brand=brand_name, configs=configs)
    data.rejected.extend(config_rejects)

    known_ids = {c.location_id for c in configs}
    for filename, channel in AD_FILES.items():
        path = folder / filename
        if not path.exists():
            continue
        rows, issues, rejects = clean_ad_frame(
            read_csv_text(path), channel_default=channel, source=filename, known_ids=known_ids, brand=brand_name
        )
        data.campaigns.extend(rows)
        data.data_quality.extend(issues)
        data.rejected.extend(rejects)

    call_path = folder / CALL_FILE
    if call_path.exists():
        rows, issues, rejects = clean_call_frame(read_csv_text(call_path), source=CALL_FILE, known_ids=known_ids, brand=brand_name)
        data.calls.extend(rows)
        data.data_quality.extend(issues)
        data.rejected.extend(rejects)

    data.campaigns.sort(key=lambda r: (r.date, r.location_id, r.channel, r.campaign_id))
    data.calls.sort(key=lambda r: (r.date, r.location_id, r.channel, r.campaign_id))
    return data
