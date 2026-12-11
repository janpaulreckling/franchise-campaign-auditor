"""GridScale AI multi-location campaign audit.

GridScale AI and all franchise brands are fictional entities used with synthetic data.

Pipeline: load_brand_folder -> run_audit_checklist + detect_anomalies -> compute_location_metrics
          -> get_takeaway -> BrandAuditReport (-> excel_exporter.build_tracker_bytes)
"""

from __future__ import annotations

from pathlib import Path
from typing import Union

from .anomalies import detect_anomalies
from .auditor import compute_location_metrics, run_audit_checklist, sort_flags, window_from_rows
from .cleaning import BrandData, load_brand_folder
from .models import BrandAuditReport, Severity
from .summarizer import get_takeaway

__all__ = [
    "BrandData",
    "build_brand_report",
    "list_brand_folders",
    "load_brand_folder",
]


def list_brand_folders(root: Union[str, Path]) -> list[Path]:
    """Brand folders are any child directory containing a location_config.csv."""
    root = Path(root)
    if not root.exists():
        return []
    return sorted(p for p in root.iterdir() if p.is_dir() and (p / "location_config.csv").exists())


def build_brand_report(folder: Union[str, Path], takeaway_mode: str = "offline") -> tuple[BrandAuditReport, BrandData]:
    """Run the full pipeline for one brand folder. Returns the report and the cleaned data."""
    data = load_brand_folder(folder)
    window = window_from_rows(data.campaigns, data.calls)
    flags = sort_flags(
        run_audit_checklist(data.configs, data.campaigns, data.calls, window)
        + detect_anomalies(data.configs, data.campaigns, data.calls, window)
    )
    metrics = compute_location_metrics(data.configs, data.campaigns, data.calls, window)
    draft = BrandAuditReport(
        brand=data.brand,
        window_start=window.start,
        window_end=window.end,
        window_days=window.days,
        flags=flags,
        metrics=metrics,
        data_quality=data.data_quality,
        total_spend=round(sum(m.spend for m in metrics), 2),
        total_clicks=sum(m.clicks for m in metrics),
        total_conversions=sum(m.conversions for m in metrics),
        total_calls=sum(m.calls for m in metrics),
        critical_count=sum(1 for f in flags if f.severity == Severity.CRITICAL),
        warning_count=sum(1 for f in flags if f.severity == Severity.WARNING),
    )
    text, mode_used = get_takeaway(draft, mode=takeaway_mode)  # type: ignore[arg-type]
    report = draft.model_copy(update={"takeaway": text, "takeaway_mode": mode_used})
    return report, data
