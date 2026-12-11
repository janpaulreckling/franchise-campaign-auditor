"""Formatted multi-tab Excel tracker for Account Teams (openpyxl).

Tabs: Executive_Summary, Audit_Flags, Location_Metrics, Cleaned_Data.
KPIs and rates are live Excel formulas so the team can audit the math in the sheet.
"""

from __future__ import annotations

from collections.abc import Iterable
from io import BytesIO
from pathlib import Path
from typing import Union

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.workbook.properties import CalcProperties

from .models import AuditFlag, BrandAuditReport, CampaignRow, Severity

SHEET_NAMES = ["Executive_Summary", "Audit_Flags", "Location_Metrics", "Cleaned_Data"]

HEADER_FILL = PatternFill("solid", fgColor="1F4E78")
HEADER_FONT = Font(bold=True, color="FFFFFF")
CRITICAL_FILL = PatternFill("solid", fgColor="FFC7CE")
CRITICAL_FONT = Font(color="9C0006", bold=True)
WARNING_FILL = PatternFill("solid", fgColor="FFEB9C")
WARNING_FONT = Font(color="9C5700", bold=True)
THIN = Side(style="thin", color="BFBFBF")
BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)

FMT_CURRENCY = "$#,##0.00"
FMT_PERCENT = "0.0%"
FMT_INT = "#,##0"
FMT_DATE = "yyyy-mm-dd"

FLAG_HEADERS = [
    "Severity",
    "Brand",
    "Location ID",
    "Location Name",
    "Rule Code",
    "Category",
    "Metric",
    "Metric Value",
    "Threshold",
    "Details",
    "Recommended Action",
]
METRIC_HEADERS = [
    "Location ID",
    "Location Name",
    "Spend",
    "Budget (Prorated)",
    "Pacing %",
    "Clicks",
    "Conversions",
    "Tracked Calls",
    "CPC",
    "CPA",
    "Critical Flags",
    "Warning Flags",
]
CLEAN_HEADERS = [
    "Date",
    "Location ID",
    "Brand",
    "Channel",
    "Campaign ID",
    "Campaign Name",
    "Campaign Status",
    "UTM Campaign",
    "Spend",
    "Impressions",
    "Clicks",
    "Conversions",
]


def _style_header(ws, row: int, ncols: int) -> None:
    for col in range(1, ncols + 1):
        cell = ws.cell(row=row, column=col)
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = BORDER
    ws.row_dimensions[row].height = 30


def _autosize(ws, min_width: int = 10, max_width: int = 60) -> None:
    widths: dict[int, int] = {}
    for row in ws.iter_rows():
        for cell in row:
            if cell.value is None:
                continue
            length = len(str(cell.value)) if not str(cell.value).startswith("=") else 12
            widths[cell.column] = max(widths.get(cell.column, 0), length)
    for col, width in widths.items():
        ws.column_dimensions[get_column_letter(col)].width = max(min_width, min(max_width, width + 2))


def _severity_fill(severity: str):
    if severity == Severity.CRITICAL.value:
        return CRITICAL_FILL, CRITICAL_FONT
    if severity == Severity.WARNING.value:
        return WARNING_FILL, WARNING_FONT
    return None, None


def sort_for_tracker(flags: Iterable[AuditFlag]) -> list[AuditFlag]:
    order = {Severity.CRITICAL: 0, Severity.WARNING: 1, Severity.OK: 2}
    return sorted(flags, key=lambda f: (order[f.severity], f.brand, f.location_id, f.rule_code))


def _write_summary(wb: Workbook, report: BrandAuditReport, n_locations: int, n_flags: int) -> None:
    ws = wb.active
    ws.title = "Executive_Summary"
    ws["A1"] = "GridScale AI - Multi-Location Audit Tracker"
    ws["A1"].font = Font(bold=True, size=16, color="1F4E78")
    ws["A2"] = f"Brand: {report.brand}"
    ws["A2"].font = Font(bold=True, size=12)
    ws["A3"] = (
        f"Reporting window: {report.window_start:%Y-%m-%d} to {report.window_end:%Y-%m-%d} "
        f"({report.window_days} days; current week = last 7 days)"
    )

    header_row = 5
    for col, title in enumerate(["KPI", "Value"], start=1):
        ws.cell(row=header_row, column=col, value=title)
    _style_header(ws, header_row, 2)

    m_last = n_locations + 1
    f_last = max(n_flags + 1, 2)
    spend_r, conv_r = header_row + 1, header_row + 2
    rows = [
        ("Total spend", f"=SUM(Location_Metrics!C2:C{m_last})", FMT_CURRENCY),
        ("Total conversions", f"=SUM(Location_Metrics!G2:G{m_last})", FMT_INT),
        ("Total tracked calls", f"=SUM(Location_Metrics!H2:H{m_last})", FMT_INT),
        ("Blended CPA", f'=IFERROR(B{spend_r}/B{conv_r},"n/a")', FMT_CURRENCY),
        ("CRITICAL flags", f'=COUNTIF(Audit_Flags!A2:A{f_last},"CRITICAL")', FMT_INT),
        ("WARNING flags", f'=COUNTIF(Audit_Flags!A2:A{f_last},"WARNING")', FMT_INT),
        ("Locations with at least one flag", f"=SUMPRODUCT(--((Location_Metrics!K2:K{m_last}+Location_Metrics!L2:L{m_last})>0))", FMT_INT),
        ("Data-quality log entries", len(report.data_quality), FMT_INT),
    ]
    for i, (label, value, fmt) in enumerate(rows, start=1):
        r = header_row + i
        ws.cell(row=r, column=1, value=label).border = BORDER
        cell = ws.cell(row=r, column=2, value=value)
        cell.number_format = fmt
        cell.border = BORDER

    takeaway_row = header_row + len(rows) + 2
    ws.cell(row=takeaway_row, column=1, value="Account Team Takeaway").font = Font(bold=True, size=12, color="1F4E78")
    ws.merge_cells(start_row=takeaway_row + 1, start_column=1, end_row=takeaway_row + 1, end_column=6)
    text_cell = ws.cell(row=takeaway_row + 1, column=1, value=report.takeaway or "No takeaway generated.")
    text_cell.alignment = Alignment(wrap_text=True, vertical="top")
    ws.row_dimensions[takeaway_row + 1].height = 96
    ws.cell(row=takeaway_row + 2, column=1, value=f"Takeaway mode: {report.takeaway_mode or 'offline'}").font = Font(
        italic=True, color="7F7F7F"
    )

    dq_row = takeaway_row + 4
    ws.cell(row=dq_row, column=1, value="Data-quality log (AUDIT_DATA_QUALITY)").font = Font(bold=True, size=12, color="1F4E78")
    for col, title in enumerate(["Source File", "Message", "Count", "Severity"], start=1):
        ws.cell(row=dq_row + 1, column=col, value=title)
    _style_header(ws, dq_row + 1, 4)
    for i, issue in enumerate(report.data_quality, start=dq_row + 2):
        ws.cell(row=i, column=1, value=issue.source_file)
        ws.cell(row=i, column=2, value=issue.message)
        ws.cell(row=i, column=3, value=issue.count)
        ws.cell(row=i, column=4, value=issue.severity.value)
    _autosize(ws, max_width=70)
    ws.column_dimensions["A"].width = max(ws.column_dimensions["A"].width, 34)
    ws.column_dimensions["B"].width = max(ws.column_dimensions["B"].width, 22)
    ws.sheet_view.showGridLines = False


def _write_flags(wb: Workbook, flags: list[AuditFlag]) -> None:
    ws = wb.create_sheet("Audit_Flags")
    for col, title in enumerate(FLAG_HEADERS, start=1):
        ws.cell(row=1, column=col, value=title)
    _style_header(ws, 1, len(FLAG_HEADERS))
    for r, flag in enumerate(sort_for_tracker(flags), start=2):
        values = [
            flag.severity.value,
            flag.brand,
            flag.location_id,
            flag.location_name,
            flag.rule_code,
            flag.category,
            flag.metric_name,
            round(flag.metric_value, 4) if flag.metric_value is not None else None,
            flag.threshold,
            flag.details,
            flag.recommended_action,
        ]
        fill, font = _severity_fill(flag.severity.value)
        for col, value in enumerate(values, start=1):
            cell = ws.cell(row=r, column=col, value=value)
            cell.border = BORDER
            cell.alignment = Alignment(vertical="top", wrap_text=col in (10, 11))
            if fill:
                cell.fill = fill
            if col == 1 and font:
                cell.font = font
    if flags:
        ws.auto_filter.ref = f"A1:{get_column_letter(len(FLAG_HEADERS))}{len(flags) + 1}"
    ws.freeze_panes = "A2"
    _autosize(ws, max_width=60)
    ws.column_dimensions["J"].width = 60
    ws.column_dimensions["K"].width = 60


def _write_metrics(wb: Workbook, report: BrandAuditReport, flags: list[AuditFlag]) -> None:
    ws = wb.create_sheet("Location_Metrics")
    for col, title in enumerate(METRIC_HEADERS, start=1):
        ws.cell(row=1, column=col, value=title)
    _style_header(ws, 1, len(METRIC_HEADERS))
    flag_last = max(len(flags) + 1, 2)
    severity_by_location = {}
    for f in flags:
        severity_by_location.setdefault(f.location_id, set()).add(f.severity)

    for r, m in enumerate(report.metrics, start=2):
        ws.cell(row=r, column=1, value=m.location_id)
        ws.cell(row=r, column=2, value=m.location_name)
        ws.cell(row=r, column=3, value=m.spend).number_format = FMT_CURRENCY
        ws.cell(row=r, column=4, value=m.budget_prorated).number_format = FMT_CURRENCY
        ws.cell(row=r, column=5, value=f'=IFERROR(C{r}/D{r},"")').number_format = FMT_PERCENT
        ws.cell(row=r, column=6, value=m.clicks).number_format = FMT_INT
        ws.cell(row=r, column=7, value=m.conversions).number_format = FMT_INT
        ws.cell(row=r, column=8, value=m.calls).number_format = FMT_INT
        ws.cell(row=r, column=9, value=f'=IFERROR(C{r}/F{r},"")').number_format = FMT_CURRENCY
        ws.cell(row=r, column=10, value=f'=IFERROR(C{r}/G{r},"")').number_format = FMT_CURRENCY
        ws.cell(row=r, column=11, value=f'=COUNTIFS(Audit_Flags!$C$2:$C${flag_last},A{r},Audit_Flags!$A$2:$A${flag_last},"CRITICAL")')
        ws.cell(row=r, column=12, value=f'=COUNTIFS(Audit_Flags!$C$2:$C${flag_last},A{r},Audit_Flags!$A$2:$A${flag_last},"WARNING")')
        sevs = severity_by_location.get(m.location_id, set())
        fill, font = (
            (CRITICAL_FILL, CRITICAL_FONT)
            if Severity.CRITICAL in sevs
            else ((WARNING_FILL, WARNING_FONT) if Severity.WARNING in sevs else (None, None))
        )
        for col in range(1, len(METRIC_HEADERS) + 1):
            cell = ws.cell(row=r, column=col)
            cell.border = BORDER
            if fill:
                cell.fill = fill
        if fill:
            ws.cell(row=r, column=1).font = font
    ws.auto_filter.ref = f"A1:{get_column_letter(len(METRIC_HEADERS))}{len(report.metrics) + 1}"
    ws.freeze_panes = "A2"
    _autosize(ws)


def _write_clean(wb: Workbook, campaigns: list[CampaignRow]) -> None:
    ws = wb.create_sheet("Cleaned_Data")
    for col, title in enumerate(CLEAN_HEADERS, start=1):
        ws.cell(row=1, column=col, value=title)
    _style_header(ws, 1, len(CLEAN_HEADERS))
    for r, row in enumerate(campaigns, start=2):
        values = [
            row.date,
            row.location_id,
            row.brand,
            row.channel,
            row.campaign_id,
            row.campaign_name,
            row.campaign_status,
            row.utm_campaign or "",
            row.spend,
            row.impressions,
            row.clicks,
            row.conversions,
        ]
        for col, value in enumerate(values, start=1):
            cell = ws.cell(row=r, column=col, value=value)
            if col == 1:
                cell.number_format = FMT_DATE
            elif col == 9:
                cell.number_format = FMT_CURRENCY
            elif col in (10, 11, 12):
                cell.number_format = FMT_INT
    if campaigns:
        ws.auto_filter.ref = f"A1:{get_column_letter(len(CLEAN_HEADERS))}{len(campaigns) + 1}"
    ws.freeze_panes = "A2"
    _autosize(ws)


def build_tracker_workbook(report: BrandAuditReport, campaigns: list[CampaignRow]) -> Workbook:
    wb = Workbook()
    _write_summary(wb, report, n_locations=len(report.metrics), n_flags=len(report.flags))
    _write_flags(wb, report.flags)
    _write_metrics(wb, report, report.flags)
    _write_clean(wb, campaigns)
    wb.calculation = CalcProperties(fullCalcOnLoad=True)
    return wb


def build_tracker_bytes(report: BrandAuditReport, campaigns: list[CampaignRow]) -> bytes:
    buffer = BytesIO()
    build_tracker_workbook(report, campaigns).save(buffer)
    return buffer.getvalue()


def write_tracker(report: BrandAuditReport, campaigns: list[CampaignRow], path: Union[str, Path]) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    build_tracker_workbook(report, campaigns).save(path)
    return path
