"""Holdout end-to-end tests over the three synthetic brands.

PLANTED is the answer key written when the datasets were generated. The tests assert
0 false negatives (every planted issue is flagged) and no unplanted location/rule flags.
GridScale AI and all franchise brands are fictional entities used with synthetic data.
"""

import re
from pathlib import Path

import pytest

import gridscale_audit.summarizer as summarizer
from gridscale_audit import build_brand_report, list_brand_folders
from gridscale_audit.models import Severity

DATA = Path(__file__).resolve().parents[1] / "data" / "synthetic"

PLANTED = {
    "apex_dental": {
        ("APX-004", "BUDGET_OVERPACING", Severity.CRITICAL),
        ("APX-007", "MISSING_CALL_TRACKING", Severity.CRITICAL),
        ("APX-012", "MISSING_CALL_TRACKING", Severity.CRITICAL),
        ("APX-010", "CPC_SPIKE", Severity.CRITICAL),
    },
    "ironcore_fitness": {
        ("ICF-003", "PAUSED_WITH_SPEND", Severity.CRITICAL),
        ("ICF-009", "PAUSED_WITH_SPEND", Severity.CRITICAL),
        ("ICF-005", "INVALID_UTM", Severity.WARNING),
        ("ICF-013", "INVALID_UTM", Severity.WARNING),
    },
    "clearview_home": {
        ("CVH-006", "ZERO_CONVERSION_BURN", Severity.CRITICAL),
        ("CVH-011", "ZERO_CONVERSION_BURN", Severity.CRITICAL),
        ("CVH-002", "GEO_RADIUS_MISMATCH", Severity.WARNING),
        ("CVH-009", "GEO_RADIUS_MISMATCH", Severity.WARNING),
    },
}


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)


@pytest.fixture(scope="module")
def reports():
    return {f.name: build_brand_report(f, takeaway_mode="offline")[0] for f in list_brand_folders(DATA)}


def test_all_three_brands_are_discovered():
    assert {f.name for f in list_brand_folders(DATA)} == set(PLANTED)


@pytest.mark.parametrize("brand", PLANTED)
def test_zero_false_negatives_on_planted_issues(reports, brand):
    found = {(f.location_id, f.rule_code, f.severity) for f in reports[brand].flags}
    missing = PLANTED[brand] - found
    assert not missing, f"false negatives for {brand}: {sorted(missing)}"


@pytest.mark.parametrize("brand", PLANTED)
def test_no_unplanted_flags(reports, brand):
    found = {(f.location_id, f.rule_code, f.severity) for f in reports[brand].flags}
    extra = found - PLANTED[brand]
    assert not extra, f"unexpected flags for {brand}: {sorted(extra)}"


def test_each_brand_has_15_location_metrics_rows(reports):
    for name, report in reports.items():
        assert len(report.metrics) == 15, name


def test_ironcore_meta_duplicates_are_removed_and_logged(reports):
    dq = reports["ironcore_fitness"].data_quality
    dupes = [d for d in dq if "duplicate" in d.message]
    assert len(dupes) == 1 and dupes[0].source_file == "meta_ads.csv" and dupes[0].count == 3


def test_ironcore_has_no_call_tracking_flags(reports):
    rules = {f.rule_code for f in reports["ironcore_fitness"].flags}
    assert "MISSING_CALL_TRACKING" not in rules


def test_budget_overpacing_is_about_140_percent(reports):
    flag = next(f for f in reports["apex_dental"].flags if f.rule_code == "BUDGET_OVERPACING")
    assert 1.30 <= flag.metric_value <= 1.45


def test_cpc_spike_is_about_85_percent(reports):
    flag = next(f for f in reports["apex_dental"].flags if f.rule_code == "CPC_SPIKE")
    assert 0.78 <= flag.metric_value <= 0.90


def test_clearview_burn_locations_exceed_800_spend(reports):
    by_id = {m.location_id: m for m in reports["clearview_home"].metrics}
    for loc in ("CVH-006", "CVH-011"):
        flag = next(f for f in reports["clearview_home"].flags if f.location_id == loc)
        assert flag.metric_value > 800
        assert by_id[loc].conversions > 0  # prior week converted; burn is a current-week problem


@pytest.mark.parametrize("brand", PLANTED)
def test_offline_takeaway_is_three_to_five_sentences(reports, brand):
    text = reports[brand].takeaway
    assert reports[brand].takeaway_mode == "offline"
    sentences = [s for s in re.split(r"(?<=[.!?])\s+", text.strip()) if s]
    assert 3 <= len(sentences) <= 5
    assert reports[brand].brand in text


def test_takeaway_falls_back_offline_when_gemini_fails(monkeypatch, reports):
    monkeypatch.setenv("GEMINI_API_KEY", "dummy-key-not-used")

    def boom(*args, **kwargs):
        raise RuntimeError("network unavailable in CI")

    monkeypatch.setattr(summarizer, "gemini_takeaway", boom)
    text, mode = summarizer.get_takeaway(reports["apex_dental"], mode="auto")
    assert mode == "offline" and text
