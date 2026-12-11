from datetime import date, timedelta

import pytest

from gridscale_audit.anomalies import (
    detect_anomalies,
    detect_call_drop,
    detect_rate_spikes,
    detect_zero_conversion_burn,
    safe_div,
    weekly_rates,
    wow_change,
)
from gridscale_audit.auditor import LocationAgg, Window
from gridscale_audit.models import CallRow, CampaignRow, LocationConfig, Severity

START = date(2026, 11, 23)
WINDOW = Window(start=START, end=START + timedelta(days=13))
CUR = START + timedelta(days=7)  # first day of current week


def cfg() -> LocationConfig:
    return LocationConfig(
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


def agg(**kw) -> LocationAgg:
    a = LocationAgg()
    for k, v in kw.items():
        setattr(a, k, v)
    return a


def week_campaign(day: date, spend: float, clicks: int, conv: float) -> CampaignRow:
    return CampaignRow(
        date=day, location_id="APX-001", brand="Brand", channel="GOOGLE_ADS", campaign_id="C", spend=spend, clicks=clicks, conversions=conv
    )


# ---------------------------------------------------------------- safety helpers
def test_safe_div_returns_none_for_zero_or_missing_denominator():
    assert safe_div(10, 0) is None
    assert safe_div(10, None) is None
    assert safe_div(10, 4) == 2.5


def test_wow_change_is_none_when_prior_undefined():
    assert wow_change(None, 2.0) is None
    assert wow_change(0.0, 2.0) is None
    assert wow_change(2.0, None) is None
    assert wow_change(2.0, 3.0) == pytest.approx(0.5)


def test_zero_clicks_and_conversions_never_crash():
    a = agg(spend_prior=0, spend_cur=300, clicks_prior=0, clicks_cur=0, conv_prior=0, conv_cur=0)
    rates = weekly_rates(a)
    assert rates.cpc_prior is None and rates.cpc_cur is None
    assert rates.cpa_prior is None and rates.cpa_cur is None
    assert detect_rate_spikes(cfg(), a) == []


# ---------------------------------------------------------------- CPC / CPA spikes
@pytest.mark.parametrize(
    "cur_clicks,expected",
    [
        (50, (Severity.WARNING, "CPC_SPIKE")),  # CPC 2.00 -> 3.00 (+50%)
        (30, (Severity.CRITICAL, "CPC_SPIKE")),  # CPC 2.00 -> 5.00 (+150%)
        (80, None),  # CPC 2.00 -> 1.25 (down)
    ],
)
def test_cpc_spike_thresholds(cur_clicks, expected):
    # prior: spend 200 / 100 clicks = CPC 2.00 ; current spend 150
    a = agg(spend_prior=200, clicks_prior=100, conv_prior=10, spend_cur=150, clicks_cur=cur_clicks, conv_cur=10)
    flags = detect_rate_spikes(cfg(), a)
    cpc_flags = [f for f in flags if f.rule_code == "CPC_SPIKE"]
    if expected is None:
        assert cpc_flags == []
    else:
        assert (cpc_flags[0].severity, cpc_flags[0].rule_code) == expected


def test_cpc_change_of_30_percent_is_not_flagged():
    # prior CPC 2.00 ; current CPC 2.60 (+30%)
    a = agg(spend_prior=200, clicks_prior=100, conv_prior=10, spend_cur=130, clicks_cur=50, conv_cur=10)
    assert [f for f in detect_rate_spikes(cfg(), a) if f.rule_code == "CPC_SPIKE"] == []


def test_cpa_spike_is_detected_and_graded():
    # prior CPA 100 (spend 200 / 2 conv); current CPA 190 (spend 190 / 1 conv) -> +90% CRITICAL
    a = agg(spend_prior=200, clicks_prior=100, conv_prior=2, spend_cur=190, clicks_cur=100, conv_cur=1)
    cpa = [f for f in detect_rate_spikes(cfg(), a) if f.rule_code == "CPA_SPIKE"]
    assert len(cpa) == 1 and cpa[0].severity == Severity.CRITICAL


def test_rate_spikes_require_minimum_current_spend():
    a = agg(spend_prior=50, clicks_prior=10, conv_prior=1, spend_cur=99, clicks_cur=2, conv_cur=0)
    assert detect_rate_spikes(cfg(), a) == []


def test_cpa_not_judged_when_current_conversions_are_zero():
    a = agg(spend_prior=200, clicks_prior=100, conv_prior=2, spend_cur=300, clicks_cur=100, conv_cur=0)
    assert [f for f in detect_rate_spikes(cfg(), a) if f.rule_code == "CPA_SPIKE"] == []


# ---------------------------------------------------------------- zero-conversion burn
def test_zero_conversion_burn_at_threshold_is_critical():
    f = detect_zero_conversion_burn(cfg(), agg(spend_cur=500, conv_cur=0, calls_cur=0))
    assert f is not None and f.severity == Severity.CRITICAL and f.rule_code == "ZERO_CONVERSION_BURN"


def test_zero_conversion_burn_below_500_is_not_flagged():
    assert detect_zero_conversion_burn(cfg(), agg(spend_cur=499.99, conv_cur=0, calls_cur=0)) is None


def test_zero_conversion_burn_needs_zero_calls_too():
    assert detect_zero_conversion_burn(cfg(), agg(spend_cur=900, conv_cur=0, calls_cur=1)) is None


def test_zero_conversion_burn_needs_zero_conversions():
    assert detect_zero_conversion_burn(cfg(), agg(spend_cur=900, conv_cur=1, calls_cur=0)) is None


# ---------------------------------------------------------------- call-volume drops
def test_call_drop_critical_at_75_percent():
    f = detect_call_drop(cfg(), agg(calls_prior=20, calls_cur=5))
    assert f is not None and f.severity == Severity.CRITICAL and f.rule_code == "CALL_VOLUME_DROP"


def test_call_drop_warning_at_50_percent():
    f = detect_call_drop(cfg(), agg(calls_prior=20, calls_cur=10))
    assert f is not None and f.severity == Severity.WARNING


def test_small_call_base_is_not_judged():
    assert detect_call_drop(cfg(), agg(calls_prior=8, calls_cur=0)) is None


def test_small_call_drop_is_not_flagged():
    assert detect_call_drop(cfg(), agg(calls_prior=20, calls_cur=12)) is None


# ---------------------------------------------------------------- full detector
def test_detect_anomalies_end_to_end_on_small_frame():
    campaigns = [
        week_campaign(START, spend=200, clicks=100, conv=2),  # prior week
        week_campaign(CUR, spend=600, clicks=100, conv=0),  # current week: burn
    ]
    calls = [CallRow(date=START, location_id="APX-001", brand="Brand", channel="GOOGLE_ADS", campaign_id="C", tracked_calls=3)]
    flags = detect_anomalies([cfg()], campaigns, calls, WINDOW)
    rules = {f.rule_code for f in flags}
    assert "ZERO_CONVERSION_BURN" in rules
    assert flags[0].severity == Severity.CRITICAL
