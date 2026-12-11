"""Deterministic Multi-Location Audit Checklist.

Every threshold lives in this module as a named constant. No LLM is involved in any check.
See docs/audit-playbook.md for the operator-facing version of these rules.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Optional

from .models import AuditFlag, CallRow, CampaignRow, LocationConfig, LocationMetrics, Severity

# ---- thresholds (keep in sync with docs/audit-playbook.md) ----
PACING_OVER_CRITICAL = 1.20
PACING_OVER_WARNING = 1.10
PACING_UNDER_CRITICAL = 0.50
PACING_UNDER_WARNING = 0.70
PACING_MONTH_DAYS = 30.0
CALL_TRACKING_MIN_SPEND = 100.0
CALL_TRACKING_PRIOR_CALLS = 10
GEO_TOLERANCE_MILES = 0.0


@dataclass(frozen=True)
class Window:
    """Reporting window. The last 7 days are the 'current week', the 7 before are the 'prior week'."""

    start: date
    end: date

    @property
    def days(self) -> int:
        return (self.end - self.start).days + 1

    @property
    def current_start(self) -> date:
        return max(self.start, self.end - timedelta(days=6))

    @property
    def prior_start(self) -> date:
        return self.current_start - timedelta(days=7)

    def in_current(self, d: date) -> bool:
        return self.current_start <= d <= self.end

    def in_prior(self, d: date) -> bool:
        return self.prior_start <= d < self.current_start and d >= self.start


def window_from_rows(campaigns: list[CampaignRow], calls: list[CallRow]) -> Window:
    dates = [r.date for r in campaigns] + [r.date for r in calls]
    if not dates:
        raise ValueError("cannot infer a reporting window from empty data")
    return Window(start=min(dates), end=max(dates))


@dataclass
class LocationAgg:
    """Per-location aggregates shared by the auditor and the anomaly detector."""

    spend: float = 0.0
    spend_cur: float = 0.0
    spend_prior: float = 0.0
    clicks_cur: int = 0
    clicks_prior: int = 0
    conv_cur: float = 0.0
    conv_prior: float = 0.0
    calls_cur: int = 0
    calls_prior: int = 0
    calls_total: int = 0
    paused_rows: int = 0
    utm_bad_rows: int = 0
    rows: int = 0
    channels: set[str] = field(default_factory=set)


def utm_is_bad(row: CampaignRow) -> bool:
    utm = (row.utm_campaign or "").strip().lower()
    return not utm or row.location_id.lower() not in utm


def build_aggregates(campaigns: list[CampaignRow], calls: list[CallRow], window: Window) -> dict[str, LocationAgg]:
    aggs: dict[str, LocationAgg] = defaultdict(LocationAgg)
    for r in campaigns:
        a = aggs[r.location_id]
        a.rows += 1
        a.channels.add(r.channel)
        a.spend += r.spend
        if r.campaign_status == "PAUSED":
            a.paused_rows += 1
        if utm_is_bad(r):
            a.utm_bad_rows += 1
        if window.in_current(r.date):
            a.spend_cur += r.spend
            a.clicks_cur += r.clicks
            a.conv_cur += r.conversions
        elif window.in_prior(r.date):
            a.spend_prior += r.spend
            a.clicks_prior += r.clicks
            a.conv_prior += r.conversions
    for c in calls:
        a = aggs[c.location_id]
        a.calls_total += c.tracked_calls
        if window.in_current(c.date):
            a.calls_cur += c.tracked_calls
        elif window.in_prior(c.date):
            a.calls_prior += c.tracked_calls
    return dict(aggs)


def pacing_ratio(spend: float, budget_prorated: float) -> Optional[float]:
    if budget_prorated <= 0:
        return None
    return spend / budget_prorated


def prorated_budget(config: LocationConfig, window: Window) -> float:
    return config.monthly_budget_target * window.days / PACING_MONTH_DAYS


def compute_location_metrics(
    configs: list[LocationConfig],
    campaigns: list[CampaignRow],
    calls: list[CallRow],
    window: Window,
) -> list[LocationMetrics]:
    aggs = build_aggregates(campaigns, calls, window)
    out: list[LocationMetrics] = []
    for cfg in configs:
        a = aggs.get(cfg.location_id, LocationAgg())
        budget = prorated_budget(cfg, window)
        conv = a.conv_cur + a.conv_prior
        clicks = a.clicks_cur + a.clicks_prior
        out.append(
            LocationMetrics(
                location_id=cfg.location_id,
                location_name=cfg.location_name,
                brand=cfg.brand,
                spend=round(a.spend, 2),
                budget_prorated=round(budget, 2),
                pacing_pct=pacing_ratio(a.spend, budget),
                clicks=clicks,
                conversions=conv,
                calls=a.calls_total,
                cpc=(a.spend / clicks) if clicks > 0 else None,
                cpa=(a.spend / conv) if conv > 0 else None,
            )
        )
    return out


def _flag(
    cfg: LocationConfig, rule: str, severity: Severity, metric: str, value: Optional[float], threshold: str, details: str, action: str
) -> AuditFlag:
    return AuditFlag(
        brand=cfg.brand,
        location_id=cfg.location_id,
        location_name=cfg.location_name,
        rule_code=rule,
        category="AUDIT",
        severity=severity,
        metric_name=metric,
        metric_value=value,
        threshold=threshold,
        details=details,
        recommended_action=action,
    )


# ---- individual checks (pure functions, unit-tested) ----
def check_budget_pacing(cfg: LocationConfig, agg: LocationAgg, window: Window) -> Optional[AuditFlag]:
    budget = prorated_budget(cfg, window)
    ratio = pacing_ratio(agg.spend, budget)
    if ratio is None:
        return None
    if ratio > PACING_OVER_CRITICAL:
        sev, rule, thr = Severity.CRITICAL, "BUDGET_OVERPACING", f">{PACING_OVER_CRITICAL:.0%}"
    elif ratio > PACING_OVER_WARNING:
        sev, rule, thr = Severity.WARNING, "BUDGET_OVERPACING", f">{PACING_OVER_WARNING:.0%}"
    elif ratio < PACING_UNDER_CRITICAL:
        sev, rule, thr = Severity.CRITICAL, "BUDGET_UNDERPACING", f"<{PACING_UNDER_CRITICAL:.0%}"
    elif ratio < PACING_UNDER_WARNING:
        sev, rule, thr = Severity.WARNING, "BUDGET_UNDERPACING", f"<{PACING_UNDER_WARNING:.0%}"
    else:
        return None
    action = (
        "Cap daily budgets or lower bids until pacing returns to 100%."
        if rule == "BUDGET_OVERPACING"
        else "Check disapprovals, bid caps and budget limits; raise budget or bids if demand supports it."
    )
    return _flag(
        cfg,
        rule,
        sev,
        "pacing_pct",
        round(ratio, 4),
        thr,
        f"Spend ${agg.spend:,.2f} vs prorated target ${budget:,.2f} ({ratio:.0%}) over {window.days} days.",
        action,
    )


def check_call_tracking(cfg: LocationConfig, agg: LocationAgg) -> Optional[AuditFlag]:
    if not cfg.requires_call_tracking or agg.spend <= CALL_TRACKING_MIN_SPEND:
        return None
    no_tracking = not cfg.call_tracking_active
    dropped_to_zero = agg.calls_cur == 0 and agg.calls_prior > CALL_TRACKING_PRIOR_CALLS
    if not (no_tracking or dropped_to_zero):
        return None
    reason = "call tracking is inactive in config" if no_tracking else f"0 tracked calls this week vs {agg.calls_prior} last week"
    return _flag(
        cfg,
        "MISSING_CALL_TRACKING",
        Severity.CRITICAL,
        "tracked_calls_cur_week",
        float(agg.calls_cur),
        f"active spend >${CALL_TRACKING_MIN_SPEND:,.0f} and call tracking verified",
        f"Spend ${agg.spend:,.2f} with {reason}.",
        "Re-attach the call-tracking number to the Google Ads call extension and verify a test call.",
    )


def check_utm(cfg: LocationConfig, agg: LocationAgg) -> Optional[AuditFlag]:
    if agg.utm_bad_rows == 0:
        return None
    return _flag(
        cfg,
        "INVALID_UTM",
        Severity.WARNING,
        "utm_bad_rows",
        float(agg.utm_bad_rows),
        "utm_campaign present and contains location_id",
        f"{agg.utm_bad_rows} of {agg.rows} campaign rows have a missing utm_campaign or one without {cfg.location_id}.",
        "Add UTM templates with the location_id to every campaign's final URL and re-tag.",
    )


def check_paused_with_spend(cfg: LocationConfig, agg: LocationAgg) -> Optional[AuditFlag]:
    paused = cfg.campaign_status.upper() == "PAUSED" or agg.paused_rows > 0
    if not paused or agg.spend <= 0:
        return None
    return _flag(
        cfg,
        "PAUSED_WITH_SPEND",
        Severity.CRITICAL,
        "spend",
        round(agg.spend, 2),
        "spend = $0 while status is PAUSED",
        f"Status PAUSED in config/platform but ${agg.spend:,.2f} spent in the window.",
        "Confirm the pause in the ad platform; stop serving or remove the campaign and review the billing.",
    )


def check_geo_radius(cfg: LocationConfig) -> Optional[AuditFlag]:
    if cfg.configured_radius_miles <= cfg.max_allowed_radius_miles + GEO_TOLERANCE_MILES:
        return None
    return _flag(
        cfg,
        "GEO_RADIUS_MISMATCH",
        Severity.WARNING,
        "configured_radius_miles",
        cfg.configured_radius_miles,
        f"<= {cfg.max_allowed_radius_miles:g} miles",
        f"Configured radius {cfg.configured_radius_miles:g} mi exceeds the allowed {cfg.max_allowed_radius_miles:g} mi.",
        "Reduce the targeting radius to the franchise's service area.",
    )


def run_audit_checklist(
    configs: list[LocationConfig],
    campaigns: list[CampaignRow],
    calls: list[CallRow],
    window: Optional[Window] = None,
) -> list[AuditFlag]:
    """Run every checklist rule for every location. Returns flags sorted CRITICAL first."""
    window = window or window_from_rows(campaigns, calls)
    aggs = build_aggregates(campaigns, calls, window)
    flags: list[AuditFlag] = []
    for cfg in configs:
        agg = aggs.get(cfg.location_id, LocationAgg())
        candidates = [
            check_budget_pacing(cfg, agg, window),
            check_call_tracking(cfg, agg),
            check_utm(cfg, agg),
            check_paused_with_spend(cfg, agg),
            check_geo_radius(cfg),
        ]
        flags.extend(f for f in candidates if f is not None)
    return sort_flags(flags)


def sort_flags(flags: list[AuditFlag]) -> list[AuditFlag]:
    order = {Severity.CRITICAL: 0, Severity.WARNING: 1, Severity.OK: 2}
    return sorted(flags, key=lambda f: (order[f.severity], f.brand, f.location_id, f.rule_code))
