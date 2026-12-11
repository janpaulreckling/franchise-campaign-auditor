from pathlib import Path

import pytest

from gridscale_audit.cleaning import (
    load_brand_folder,
    normalize_channel,
    normalize_location_id,
    parse_bool,
)

DATA = Path(__file__).resolve().parents[1] / "data" / "synthetic"

CONFIG_HEADER = (
    "location_id,location_name,brand,monthly_budget_target,requires_call_tracking,"
    "call_tracking_active,campaign_status,configured_radius_miles,max_allowed_radius_miles"
)
AD_HEADER = "date,location_id,channel,campaign_id,campaign_name,campaign_status,utm_campaign,spend,impressions,clicks,conversions"


def make_brand(tmp_path: Path, ads: list[str], config_rows: list[str] | None = None) -> Path:
    folder = tmp_path / "brand"
    folder.mkdir()
    config_rows = config_rows or [
        "  apx-001 ,Loc One,Test Brand,3000,TRUE,TRUE,ACTIVE,10,20",
        "APX-002,Loc Two,Test Brand,3000,TRUE,TRUE,ACTIVE,10,20",
    ]
    (folder / "location_config.csv").write_text("\n".join([CONFIG_HEADER, *config_rows]) + "\n")
    (folder / "google_ads.csv").write_text("\n".join([AD_HEADER, *ads]) + "\n")
    return folder


def test_normalize_location_id_strips_and_uppercases():
    assert normalize_location_id("  apx-001 ") == "APX-001"
    assert normalize_location_id(None) == ""


def test_normalize_channel_standardizes_names():
    assert normalize_channel("Google Ads") == "GOOGLE_ADS"
    assert normalize_channel(" meta-ads ") == "META_ADS"


@pytest.mark.parametrize("value,expected", [("TRUE", True), ("true", True), ("1", True), ("FALSE", False), ("", False)])
def test_parse_bool(value, expected):
    assert parse_bool(value) is expected


def test_exact_key_duplicates_are_removed_and_logged(tmp_path):
    row = "2026-12-01,APX-001,GOOGLE_ADS,C1,Camp,ENABLED,apx-001_x,10.00,100,5,1"
    folder = make_brand(tmp_path, [row, row, "2026-12-02,APX-001,GOOGLE_ADS,C1,Camp,ENABLED,apx-001_x,12.00,100,6,1"])
    data = load_brand_folder(folder)
    assert len(data.campaigns) == 2
    dq = [d for d in data.data_quality if "duplicate" in d.message]
    assert len(dq) == 1 and dq[0].count == 1 and dq[0].code == "AUDIT_DATA_QUALITY"


def test_negative_spend_is_rejected_and_logged(tmp_path):
    folder = make_brand(
        tmp_path,
        [
            "2026-12-01,APX-001,GOOGLE_ADS,C1,Camp,ENABLED,apx-001_x,-5.00,100,5,1",
            "2026-12-02,APX-001,GOOGLE_ADS,C1,Camp,ENABLED,apx-001_x,5.00,100,5,1",
        ],
    )
    data = load_brand_folder(folder)
    assert len(data.campaigns) == 1
    assert any(r["reason"] == "negative spend/clicks/conversions" for r in data.rejected)
    assert any("invalid row" in d.message for d in data.data_quality)


def test_negative_clicks_and_conversions_are_rejected(tmp_path):
    folder = make_brand(
        tmp_path,
        [
            "2026-12-01,APX-001,GOOGLE_ADS,C1,Camp,ENABLED,apx-001_x,5.00,100,-1,1",
            "2026-12-02,APX-001,GOOGLE_ADS,C1,Camp,ENABLED,apx-001_x,5.00,100,1,-2",
        ],
    )
    data = load_brand_folder(folder)
    assert data.campaigns == []
    assert len(data.rejected) == 2


def test_blank_numeric_values_are_filled_with_zero_and_logged(tmp_path):
    folder = make_brand(
        tmp_path,
        [
            "2026-12-01,APX-001,GOOGLE_ADS,C1,Camp,ENABLED,apx-001_x,5.00,100,4,",
        ],
    )
    data = load_brand_folder(folder)
    assert data.campaigns[0].conversions == 0
    assert any("'conversions'" in d.message and d.count == 1 for d in data.data_quality)


def test_location_ids_are_normalized_so_rows_join_to_config(tmp_path):
    folder = make_brand(
        tmp_path,
        [
            "2026-12-01,  apx-002 ,GOOGLE_ADS,C2,Camp,ENABLED,apx-002_x,5.00,100,4,1",
        ],
    )
    data = load_brand_folder(folder)
    assert data.campaigns[0].location_id == "APX-002"
    assert data.rejected == []


def test_unknown_location_is_rejected(tmp_path):
    folder = make_brand(
        tmp_path,
        [
            "2026-12-01,ZZZ-999,GOOGLE_ADS,C9,Camp,ENABLED,zzz-999_x,5.00,100,4,1",
        ],
    )
    data = load_brand_folder(folder)
    assert data.campaigns == []
    assert any(r["reason"] == "unknown location_id" for r in data.rejected)


def test_real_dirty_dataset_is_cleaned_without_rejections():
    data = load_brand_folder(DATA / "ironcore_fitness")
    assert data.rejected == []
    assert all(c.location_id == c.location_id.strip().upper() for c in data.campaigns)
    assert len({(c.date, c.location_id, c.channel, c.campaign_id) for c in data.campaigns}) == len(data.campaigns)
