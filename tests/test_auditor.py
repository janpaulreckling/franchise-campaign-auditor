from datetime import date, timedelta

import pytest

from gridscale_audit.auditor import (
    LocationAgg,
    Window,
    check_budget_pacing,
    check_call_tracking,
    check_geo_radius,
    check_paused_with_spend,
    check_utm,
    compute_location_metrics,
    prorated_budget,
    run_audit_checklist,
)
from gridscale_audit.models import CallRow, CampaignRow, LocationConfig, Severity

START = date(2026, 11, 23)
WINDOW = Window(start=START, end=START + timedelta(days=13))  # 14 days, prior week + current week
PRORATED_14D = 3000 * 14 / 30  # budget 3000/month -> 1400 for 14 days


def cfg(**overrides) -> LocationConfig:
    base = dict(
        location_id="APX-001",
        location_name="Loc",
        brand="Brand",
        monthly_budget_target=3000,
        requires_call_tracking=True,
        call_tracking_active=True,
        campaign_status="ACTIVE",
        configured_radius_miles=10,
        max_allowed_radius_miles=20,
    )
    base.update(overrides)
    return LocationConfig(**base)


def agg(**overrides) -> LocationAgg:
    a = LocationAgg()
    for k, v in overrides.items():
        setattr(a, k, v)
    return a


def campaign(day: date, *, loc="APX-001", spend=100.0, clicks=10, conv=1.0, utm="apx-001_google", status="ENABLED"):
    return CampaignRow(
        date=day,
        location_id=loc,
        brand="Brand",
        channel="GOOGLE_ADS",
        campaign_id="C1",
        campaign_status=status,
        utm_campaign=utm,
        spend=spend,
        clicks=clicks,
        conversions=conv,
    )


# ---------------------------------------------------------------- budget pacing
def test_prorated_budget_uses_window_days_over_30():
    assert prorated_budget(cfg(), WINDOW) == pytest.approx(PRORATED_14D)


@pytest.mark.parametrize(
    "spend_ratio,expected",
    [
        (1.25, (Severity.CRITICAL, "BUDGET_OVERPACING")),
        (1.15, (Severity.WARNING, "BUDGET_OVERPACING")),
        (0.40, (Severity.CRITICAL, "BUDGET_UNDERPACING")),
        (0.60, (Severity.WARNING, "BUDGET_UNDERPACING")),
    ],
)
def test_budget_pacing_bands(spend_ratio, expected):
    flag = check_budget_pacing(cfg(), agg(spend=PRORATED_14D * spend_ratio), WINDOW)
    assert flag is not None
    assert (flag.severity, flag.rule_code) == expected


@pytest.mark.parametrize("spend_ratio", [1.00, 1.10, 0.70, 0.85])
def test_budget_pacing_inside_bands_is_not_flagged(spend_ratio):
    assert check_budget_pacing(cfg(), agg(spend=PRORATED_14D * spend_ratio), WINDOW) is None


def test_budget_pacing_zero_budget_does_not_crash():
    assert check_budget_pacing(cfg(monthly_budget_target=0), agg(spend=50), WINDOW) is None


# ---------------------------------------------------------------- call tracking
def test_inactive_call_tracking_with_spend_is_critical():
    flag = check_call_tracking(
        cfg(call_tracking_active=False),
        agg(spend=500),
    )
    assert flag is not None and flag.severity == Severity.CRITICAL and flag.rule_code == "MISSING_CALL_TRACKING"


def test_zero_calls_after_a_busy_prior_week_is_critical():
    flag = check_call_tracking(cfg(), agg(spend=500, calls_cur=0, calls_prior=12))
    assert flag is not None and flag.rule_code == "MISSING_CALL_TRACKING"


def test_no_flag_when_spend_is_at_or_below_100():
    assert check_call_tracking(cfg(call_tracking_active=False), agg(spend=100)) is None


def test_no_flag_when_brand_does_not_require_call_tracking():
    assert check_call_tracking(cfg(requires_call_tracking=False, call_tracking_active=False), agg(spend=500)) is None


def test_no_flag_when_prior_week_had_few_calls():
    assert check_call_tracking(cfg(), agg(spend=500, calls_cur=0, calls_prior=10)) is None


# ---------------------------------------------------------------- UTM hygiene
def test_missing_utm_is_warning():
    flag = check_utm(cfg(), agg(utm_bad_rows=4, rows=4))
    assert flag is not None and flag.severity == Severity.WARNING and flag.rule_code == "INVALID_UTM"


def test_clean_utm_is_not_flagged():
    assert check_utm(cfg(), agg(utm_bad_rows=0, rows=4)) is None


def test_utm_without_location_id_is_detected_by_row_check():
    from gridscale_audit.auditor import utm_is_bad

    assert utm_is_bad(campaign(START, utm="brand_google_q4")) is True
    assert utm_is_bad(campaign(START, utm="APX-001_google_q4")) is False
    assert utm_is_bad(campaign(START, utm=None)) is True


# ---------------------------------------------------------------- status mismatch
def test_paused_in_config_with_spend_is_critical():
    flag = check_paused_with_spend(cfg(campaign_status="PAUSED"), agg(spend=42.5))
    assert flag is not None and flag.severity == Severity.CRITICAL and flag.rule_code == "PAUSED_WITH_SPEND"


def test_paused_on_platform_with_spend_is_critical():
    flag = check_paused_with_spend(cfg(), agg(spend=42.5, paused_rows=3))
    assert flag is not None and flag.rule_code == "PAUSED_WITH_SPEND"


def test_paused_with_zero_spend_is_not_flagged():
    assert check_paused_with_spend(cfg(campaign_status="PAUSED"), agg(spend=0)) is None


# ---------------------------------------------------------------- geo targeting
def test_radius_above_allowed_is_warning():
    flag = check_geo_radius(cfg(configured_radius_miles=45, max_allowed_radius_miles=20))
    assert flag is not None and flag.severity == Severity.WARNING and flag.rule_code == "GEO_RADIUS_MISMATCH"


def test_radius_equal_to_allowed_is_not_flagged():
    assert check_geo_radius(cfg(configured_radius_miles=20, max_allowed_radius_miles=20)) is None


# ---------------------------------------------------------------- metrics + checklist
def test_metrics_use_none_for_undefined_rates():
    configs = [cfg()]
    campaigns = [campaign(START, spend=50, clicks=0, conv=0)]
    metrics = compute_location_metrics(configs, campaigns, [], WINDOW)
    m = metrics[0]
    assert m.cpc is None and m.cpa is None
    assert m.spend == 50


def test_location_without_rows_still_gets_a_metrics_row():
    metrics = compute_location_metrics([cfg()], [], [], WINDOW)
    assert metrics[0].spend == 0 and metrics[0].pacing_pct == 0


def test_checklist_sorts_critical_first():
    configs = [
        cfg(location_id="APX-001", configured_radius_miles=50, max_allowed_radius_miles=20),
        cfg(location_id="APX-002", campaign_status="PAUSED"),
    ]
    campaigns = [campaign(START, loc="APX-002", spend=40, utm="apx-002_x")]
    flags = run_audit_checklist(configs, campaigns, [], WINDOW)
    severities = [f.severity for f in flags]
    assert severities == sorted(severities, key=lambda s: 0 if s == Severity.CRITICAL else 1)
    rules = {f.rule_code for f in flags}
    assert {"PAUSED_WITH_SPEND", "GEO_RADIUS_MISMATCH"} <= rules
    assert "BUDGET_UNDERPACING" in rules  # both locations spend far below prorated budget


def test_call_rows_feed_the_window_split():
    calls = [
        CallRow(date=START, location_id="APX-001", brand="B", channel="GOOGLE_ADS", campaign_id="C", tracked_calls=12),
        CallRow(date=WINDOW.end, location_id="APX-001", brand="B", channel="GOOGLE_ADS", campaign_id="C", tracked_calls=0),
    ]
    from gridscale_audit.auditor import build_aggregates

    a = build_aggregates([campaign(START, spend=600)], calls, WINDOW)["APX-001"]
    assert a.calls_prior == 12 and a.calls_cur == 0
