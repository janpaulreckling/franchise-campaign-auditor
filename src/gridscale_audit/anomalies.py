"""Week-over-week performance anomaly detection (deterministic).

Current week = last 7 days of the reporting window, prior week = the 7 days before that.
Undefined rates (0 clicks, 0 conversions) are stored as None and never raise.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from .auditor import LocationAgg, Window, build_aggregates, window_from_rows
from .models import AuditFlag, CallRow, CampaignRow, LocationConfig, Severity

# ---- thresholds (keep in sync with docs/audit-playbook.md) ----
RATE_SPIKE_WARNING = 0.40  # > +40% WoW
RATE_SPIKE_CRITICAL = 0.75  # > +75% WoW
RATE_MIN_SPEND = 100.0  # current-week spend must be >= $100 to judge CPC/CPA
BURN_MIN_SPEND = 500.0  # current-week spend >= $500 ...
BURN_MAX_CONVERSIONS = 0  # ... with 0 conversions
BURN_MAX_CALLS = 0  # ... and 0 tracked calls
CALL_DROP_MIN_PRIOR = 10  # prior week must have >= 10 calls to judge a drop
CALL_DROP_WARNING = 0.50  # >= 50% fewer calls WoW
CALL_DROP_CRITICAL = 0.75  # >= 75% fewer calls WoW


@dataclass(frozen=True)
class WeeklyRates:
    cpc_prior: Optional[float]
    cpc_cur: Optional[float]
    cpa_prior: Optional[float]
    cpa_cur: Optional[float]


def safe_div(numerator: float, denominator: float) -> Optional[float]:
    if denominator is None or denominator <= 0:
        return None
    return numerator / denominator


def weekly_rates(agg: LocationAgg) -> WeeklyRates:
    return WeeklyRates(
        cpc_prior=safe_div(agg.spend_prior, agg.clicks_prior),
        cpc_cur=safe_div(agg.spend_cur, agg.clicks_cur),
        cpa_prior=safe_div(agg.spend_prior, agg.conv_prior),
        cpa_cur=safe_div(agg.spend_cur, agg.conv_cur),
    )


def wow_change(prior: Optional[float], current: Optional[float]) -> Optional[float]:
    """Relative change current vs prior. None when either side is undefined or prior is 0."""
    if prior is None or current is None or prior <= 0:
        return None
    return current / prior - 1.0


def _rate_flag(cfg: LocationConfig, rule: str, label: str, change: float, prior: float, current: float, severity: Severity) -> AuditFlag:
    threshold = f">+{RATE_SPIKE_CRITICAL:.0%} critical / >+{RATE_SPIKE_WARNING:.0%} warning"
    return AuditFlag(
        brand=cfg.brand,
        location_id=cfg.location_id,
        location_name=cfg.location_name,
        rule_code=rule,
        category="ANOMALY",
        severity=severity,
        metric_name=f"{label}_wow_change",
        metric_value=round(change, 4),
        threshold=threshold,
        details=f"{label} ${prior:,.2f} last week -> ${current:,.2f} this week ({change:+.0%}).",
        recommended_action=("Review search terms, bids and quality scores; pause the highest-cost ad groups until the rate normalizes."),
    )


def detect_rate_spikes(cfg: LocationConfig, agg: LocationAgg) -> list[AuditFlag]:
    flags: list[AuditFlag] = []
    if agg.spend_cur < RATE_MIN_SPEND:
        return flags
    rates = weekly_rates(agg)
    cpc_change = wow_change(rates.cpc_prior, rates.cpc_cur)
    if cpc_change is not None and cpc_change > RATE_SPIKE_WARNING:
        sev = Severity.CRITICAL if cpc_change > RATE_SPIKE_CRITICAL else Severity.WARNING
        flags.append(_rate_flag(cfg, "CPC_SPIKE", "CPC", cpc_change, rates.cpc_prior, rates.cpc_cur, sev))
    cpa_change = wow_change(rates.cpa_prior, rates.cpa_cur)
    if cpa_change is not None and cpa_change > RATE_SPIKE_WARNING:
        sev = Severity.CRITICAL if cpa_change > RATE_SPIKE_CRITICAL else Severity.WARNING
        flags.append(_rate_flag(cfg, "CPA_SPIKE", "CPA", cpa_change, rates.cpa_prior, rates.cpa_cur, sev))
    return flags


def detect_zero_conversion_burn(cfg: LocationConfig, agg: LocationAgg) -> Optional[AuditFlag]:
    if agg.spend_cur < BURN_MIN_SPEND:
        return None
    if agg.conv_cur > BURN_MAX_CONVERSIONS or agg.calls_cur > BURN_MAX_CALLS:
        return None
    return AuditFlag(
        brand=cfg.brand,
        location_id=cfg.location_id,
        location_name=cfg.location_name,
        rule_code="ZERO_CONVERSION_BURN",
        category="ANOMALY",
        severity=Severity.CRITICAL,
        metric_name="spend_cur_week",
        metric_value=round(agg.spend_cur, 2),
        threshold=f">= ${BURN_MIN_SPEND:,.0f} with 0 conversions and 0 calls",
        details=(f"${agg.spend_cur:,.2f} spent this week with 0 conversions and 0 tracked calls."),
        recommended_action=(
            "Pause the location's search campaigns today, check conversion tracking and the landing page, "
            "then relaunch with a reduced budget."
        ),
    )


def detect_call_drop(cfg: LocationConfig, agg: LocationAgg) -> Optional[AuditFlag]:
    if agg.calls_prior < CALL_DROP_MIN_PRIOR:
        return None
    drop = (agg.calls_prior - agg.calls_cur) / agg.calls_prior
    if drop < CALL_DROP_WARNING:
        return None
    sev = Severity.CRITICAL if drop >= CALL_DROP_CRITICAL else Severity.WARNING
    return AuditFlag(
        brand=cfg.brand,
        location_id=cfg.location_id,
        location_name=cfg.location_name,
        rule_code="CALL_VOLUME_DROP",
        category="ANOMALY",
        severity=sev,
        metric_name="calls_wow_change",
        metric_value=round(-drop, 4),
        threshold=f">= {CALL_DROP_WARNING:.0%} fewer calls WoW (CRITICAL >= {CALL_DROP_CRITICAL:.0%})",
        details=f"Tracked calls fell from {agg.calls_prior} to {agg.calls_cur} ({-drop:+.0%}) WoW.",
        recommended_action=("Check the call-tracking number, business hours, listing phone number and call extensions."),
    )


def detect_anomalies(
    configs: list[LocationConfig],
    campaigns: list[CampaignRow],
    calls: list[CallRow],
    window: Optional[Window] = None,
) -> list[AuditFlag]:
    """Run all WoW anomaly rules for every location. CRITICAL first."""
    window = window or window_from_rows(campaigns, calls)
    aggs = build_aggregates(campaigns, calls, window)
    flags: list[AuditFlag] = []
    for cfg in configs:
        agg = aggs.get(cfg.location_id, LocationAgg())
        flags.extend(detect_rate_spikes(cfg, agg))
        burn = detect_zero_conversion_burn(cfg, agg)
        if burn:
            flags.append(burn)
        drop = detect_call_drop(cfg, agg)
        if drop:
            flags.append(drop)
    order = {Severity.CRITICAL: 0, Severity.WARNING: 1, Severity.OK: 2}
    return sorted(flags, key=lambda f: (order[f.severity], f.brand, f.location_id, f.rule_code))
