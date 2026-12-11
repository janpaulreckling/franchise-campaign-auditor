"""Streamlit UI: select brand -> run audit -> filter flags -> download .xlsx tracker.

GridScale AI and all franchise brands are fictional entities used with synthetic data.
Run with:  streamlit run app.py
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))

import pandas as pd  # noqa: E402
import streamlit as st  # noqa: E402

from gridscale_audit import build_brand_report, list_brand_folders  # noqa: E402
from gridscale_audit.excel_exporter import build_tracker_bytes  # noqa: E402
from gridscale_audit.models import Severity  # noqa: E402

DATA_ROOT = ROOT / "data" / "synthetic"
XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

st.set_page_config(page_title="GridScale AI - Franchise Campaign Auditor", layout="wide")


@st.cache_data(show_spinner="Running audit ...")
def load_report(folder: str, takeaway_mode: str):
    return build_brand_report(folder, takeaway_mode=takeaway_mode)


def brand_label(folder: Path) -> str:
    return folder.name.replace("_", " ").title()


folders = list_brand_folders(DATA_ROOT)
if not folders:
    st.error(f"No brand folders found in {DATA_ROOT}. Expected location_config.csv inside each folder.")
    st.stop()

has_key = bool(os.environ.get("GEMINI_API_KEY", "").strip())

with st.sidebar:
    st.header("1. Select brand")
    selected = st.selectbox("Brand", folders, format_func=brand_label)
    st.header("2. Run audit")
    use_live = st.checkbox(
        "Live Gemini takeaway",
        value=False,
        disabled=not has_key,
        help="Needs GEMINI_API_KEY. Without it the deterministic offline takeaway is used.",
    )
    if st.button("Run audit", type="primary", width="stretch"):
        load_report.clear()
    st.caption("Offline mode is the default. No API calls are made unless the live box is ticked.")

mode = "gemini" if use_live else "offline"
report, data = load_report(str(selected), mode)

st.title("Franchise Campaign Auditor")
st.caption(
    f"{report.brand} | window {report.window_start:%Y-%m-%d} to {report.window_end:%Y-%m-%d} "
    f"({report.window_days} days) | fictional brand, synthetic data"
)

kpi_cols = st.columns(5)
kpi_cols[0].metric("Total spend", f"${report.total_spend:,.2f}")
kpi_cols[1].metric("Conversions", f"{report.total_conversions:,.0f}")
kpi_cols[2].metric("Tracked calls", f"{report.total_calls:,}")
kpi_cols[3].metric("CRITICAL flags", report.critical_count)
kpi_cols[4].metric("WARNING flags", report.warning_count)

st.subheader("Account Team Takeaway")
st.info(report.takeaway or "No takeaway generated.")
st.caption(f"Takeaway mode: {report.takeaway_mode or 'offline'}")

st.subheader("Audit flags")
all_reports = {str(f): load_report(str(f), "offline")[0] for f in folders}
rows = [
    {
        "Brand": flag.brand,
        "Severity": flag.severity.value,
        "Location": flag.location_id,
        "Rule": flag.rule_code,
        "Category": flag.category,
        "Details": flag.details,
        "Recommended action": flag.recommended_action,
    }
    for rep in all_reports.values()
    for flag in rep.flags
]
flags_df = pd.DataFrame(rows, columns=["Brand", "Severity", "Location", "Rule", "Category", "Details", "Recommended action"])

brands_all = sorted(flags_df["Brand"].unique()) if not flags_df.empty else []
rules_all = sorted(flags_df["Rule"].unique()) if not flags_df.empty else []
f1, f2, f3 = st.columns(3)
brand_filter = f1.multiselect("Brand", brands_all, default=brands_all)
severity_filter = f2.multiselect(
    "Severity",
    [s.value for s in (Severity.CRITICAL, Severity.WARNING, Severity.OK)],
    default=[Severity.CRITICAL.value, Severity.WARNING.value],
)
rule_filter = f3.multiselect("Audit rule", rules_all, default=rules_all)

if flags_df.empty:
    st.success("No flags raised for any brand.")
else:
    view = flags_df[
        flags_df["Brand"].isin(brand_filter) & flags_df["Severity"].isin(severity_filter) & flags_df["Rule"].isin(rule_filter)
    ].copy()
    view["_order"] = view["Severity"].map({"CRITICAL": 0, "WARNING": 1, "OK": 2})
    view = view.sort_values(["_order", "Brand", "Location", "Rule"]).drop(columns="_order")
    st.caption(f"Showing {len(view)} of {len(flags_df)} flags across all brands (Excel export is per selected brand).")
    st.dataframe(view, width="stretch", hide_index=True)

st.subheader(f"Location metrics - {report.brand}")
metrics_df = pd.DataFrame([m.model_dump() for m in report.metrics])
if not metrics_df.empty:
    metrics_df = metrics_df[
        ["location_id", "location_name", "spend", "budget_prorated", "pacing_pct", "clicks", "conversions", "calls", "cpc", "cpa"]
    ]
    # pacing_pct is a ratio (1.40 = 140%); scale it for the "%" display format.
    metrics_df["pacing_pct"] = metrics_df["pacing_pct"] * 100
    st.dataframe(
        metrics_df,
        width="stretch",
        hide_index=True,
        column_config={
            "spend": st.column_config.NumberColumn("Spend", format="$%.2f"),
            "budget_prorated": st.column_config.NumberColumn("Budget (prorated)", format="$%.2f"),
            "pacing_pct": st.column_config.NumberColumn("Pacing", format="%.1f%%"),
            "cpc": st.column_config.NumberColumn("CPC", format="$%.2f"),
            "cpa": st.column_config.NumberColumn("CPA", format="$%.2f"),
        },
    )

with st.expander(f"Data-quality log ({len(report.data_quality)} entries)"):
    if report.data_quality:
        st.dataframe(
            pd.DataFrame([d.model_dump(mode="json") for d in report.data_quality]),
            width="stretch",
            hide_index=True,
        )
    else:
        st.write("No cleaning issues logged.")

st.download_button(
    "Download .xlsx tracker",
    data=build_tracker_bytes(report, data.campaigns),
    file_name=f"{report.brand.lower().replace(' ', '_')}_audit_tracker.xlsx",
    mime=XLSX_MIME,
    type="primary",
)
