from io import BytesIO
from pathlib import Path

import pytest
from openpyxl import load_workbook

from gridscale_audit import build_brand_report
from gridscale_audit.excel_exporter import SHEET_NAMES, build_tracker_bytes, write_tracker
from gridscale_audit.models import Severity

DATA = Path(__file__).resolve().parents[1] / "data" / "synthetic"


@pytest.fixture(autouse=True)
def no_gemini(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)


@pytest.fixture(scope="module")
def apex():
    return build_brand_report(DATA / "apex_dental", takeaway_mode="offline")


def load(report_bytes: bytes):
    return load_workbook(BytesIO(report_bytes))


def test_workbook_has_exactly_the_four_tabs(apex):
    report, data = apex
    wb = load(build_tracker_bytes(report, data.campaigns))
    assert wb.sheetnames == SHEET_NAMES


@pytest.mark.parametrize("sheet", SHEET_NAMES)
def test_every_sheet_is_non_empty(apex, sheet):
    report, data = apex
    ws = load(build_tracker_bytes(report, data.campaigns))[sheet]
    assert ws.max_row >= 2 and ws.max_column >= 2


def test_audit_flags_row_count_matches_report_and_is_sorted_critical_first(apex):
    report, data = apex
    ws = load(build_tracker_bytes(report, data.campaigns))["Audit_Flags"]
    severities = [ws.cell(row=r, column=1).value for r in range(2, ws.max_row + 1)]
    assert len(severities) == len(report.flags)
    assert severities == sorted(severities, key=lambda s: 0 if s == "CRITICAL" else 1)


def test_critical_rows_get_red_fill_and_warning_rows_yellow(apex):
    report, data = apex
    ws = load(build_tracker_bytes(report, data.campaigns))["Audit_Flags"]
    for r in range(2, ws.max_row + 1):
        severity = ws.cell(row=r, column=1).value
        fill = ws.cell(row=r, column=1).fill.fgColor.rgb
        if severity == Severity.CRITICAL.value:
            assert fill.endswith("FFC7CE")
        elif severity == Severity.WARNING.value:
            assert fill.endswith("FFEB9C")


def test_summary_uses_live_formulas_for_kpis(apex):
    report, data = apex
    ws = load(build_tracker_bytes(report, data.campaigns))["Executive_Summary"]
    formulas = [
        c.value
        for row in ws.iter_rows(min_row=6, max_row=14, min_col=2, max_col=2)
        for c in row
        if isinstance(c.value, str) and c.value.startswith("=")
    ]
    assert any("SUM(Location_Metrics!C2" in f for f in formulas)
    assert any("COUNTIF(Audit_Flags!A2" in f and '"CRITICAL"' in f for f in formulas)


def test_summary_contains_the_takeaway(apex):
    report, data = apex
    ws = load(build_tracker_bytes(report, data.campaigns))["Executive_Summary"]
    values = [c.value for row in ws.iter_rows() for c in row if isinstance(c.value, str)]
    assert report.takeaway in values


def test_metrics_sheet_has_currency_and_percent_formats(apex):
    report, data = apex
    ws = load(build_tracker_bytes(report, data.campaigns))["Location_Metrics"]
    assert ws["C2"].number_format == "$#,##0.00"
    assert ws["E2"].number_format == "0.0%"
    assert ws["E2"].value.startswith("=IFERROR(")


def test_cleaned_data_has_one_row_per_clean_campaign_row(apex):
    report, data = apex
    ws = load(build_tracker_bytes(report, data.campaigns))["Cleaned_Data"]
    assert ws.max_row - 1 == len(data.campaigns)


def test_write_tracker_creates_file_on_disk(apex, tmp_path):
    report, data = apex
    path = write_tracker(report, data.campaigns, tmp_path / "out" / "apex.xlsx")
    assert path.exists() and path.stat().st_size > 5_000
    assert load_workbook(path).sheetnames == SHEET_NAMES
