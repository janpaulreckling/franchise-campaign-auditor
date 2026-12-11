# franchise-campaign-auditor

Multi-location campaign audit, week-over-week anomaly detection, and a formatted Excel tracker for Technical Operations and Account Teams.

> **Disclaimer.** GridScale AI and all franchise brands (Apex Dental Group, IronCore Fitness, ClearView Home Services) are fictional entities created with synthetic datasets to model multi-location marketing operations and audit workflows.

## Executive Summary

**Problem.** Multi-location franchise brands run paid media across hundreds of locations. Budgets drift, call tracking breaks, campaigns keep spending while paused, and UTM tags go missing. Technical Account Managers usually find these problems weeks late, in spreadsheets.

**What the auditor detects.** Per location and week over week, it flags:
- budget over- and underpacing (CRITICAL above 120 %, WARNING above 110 %)
- missing or broken call tracking with active spend
- paused campaigns that still spend, and invalid UTM tags
- geo radius above the allowed limit
- CPC and CPA spikes, zero-conversion spend burn, and call-volume drops

All checks are deterministic Python. The optional Gemini takeaway only narrates results that Python has already computed.

**Deliverables.**
- **Live dashboard:** [gridscale-franchise-auditor.streamlit.app](https://gridscale-franchise-auditor.streamlit.app/). Choose a brand, run the audit, read the KPI cards and the takeaway, and filter flags by brand, severity and rule.
- **Excel tracker:** a four-tab `.xlsx` (Executive_Summary, Audit_Flags, Location_Metrics, Cleaned_Data) with live formulas and red/yellow highlights, ready for the Account Team.

Result on the synthetic data: 3 brands, 45 locations, 12 flags, all 12 planted issues found, no false positives.

## What it does

1. Ingests messy per-brand CSV exports (Google Ads, Meta Ads, LinkedIn Ads, call tracking) plus `location_config.csv`.
2. Cleans them: normalizes IDs and channels, removes key duplicates, fills blank numbers, rejects invalid rows. Every fix is logged as `AUDIT_DATA_QUALITY`.
3. Runs a deterministic audit checklist per location: budget pacing, call tracking, UTM hygiene, paused-with-spend, geo radius.
4. Runs week-over-week anomaly rules: CPC/CPA spikes, zero-conversion burn, call-volume drops.
5. Shows results in a Streamlit dashboard, exports a 4-tab `.xlsx` tracker, and writes a 3–5 sentence takeaway per brand.

All thresholds and math are Python. The optional Gemini takeaway only narrates facts that Python already computed. The rules are documented in [docs/audit-playbook.md](docs/audit-playbook.md).

## Dashboard

![Streamlit dashboard for Apex Dental Group: KPI cards, offline Account Team Takeaway and filterable audit flags](docs/screenshots/dashboard.png)

Select a brand, read the KPI cards and the takeaway, then filter flags by brand, severity and rule. The download button writes the `.xlsx` tracker for the selected brand.

## Quickstart

Requires Python 3.11+.

```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# tests and lint (also what CI runs)
pytest -v
ruff check .

# dashboard
streamlit run app.py
```

Optional live takeaway (costs API calls, off by default):

```bash
export GEMINI_API_KEY=your-key
export GEMINI_MODEL=gemini-2.5-flash   # optional, this is the default
```

Without `GEMINI_API_KEY`, the deterministic offline takeaway is used. CI never needs a key.

## Architecture

```
  data/synthetic/<brand>/            (location_config.csv + ad platform CSVs + call_tracking.csv)
            |
            v
  cleaning.py  load_brand_folder()   normalize IDs/channels -> dedupe -> fill blanks -> reject invalid
            |                         -> BrandData (cleaned rows + AUDIT_DATA_QUALITY log)
            v
  auditor.py   run_audit_checklist() budget pacing | call tracking | UTM | paused spend | geo radius
  anomalies.py detect_anomalies()    CPC/CPA spike | zero-conv burn | call drop     (WoW windows)
            |
            v
  auditor.py   compute_location_metrics()  spend, pacing %, clicks, conversions, calls, CPC, CPA
            |
            v
  summarizer.py get_takeaway()        offline template (default)  |  Gemini (if GEMINI_API_KEY)
            |
            v
  BrandAuditReport (models.py, pydantic v2)
            |                                  |
            v                                  v
  excel_exporter.py                  app.py (Streamlit)
  Executive_Summary | Audit_Flags     brand select -> run -> KPI cards -> takeaway
  Location_Metrics | Cleaned_Data     -> filter brand/severity/rule -> download .xlsx
```

## Repository layout

```
.github/workflows/ci.yml     pytest + ruff on push and PR
data/synthetic/              three fictional brands, 15 locations each, 14 days (prior + current week)
docs/audit-playbook.md       checklist, anomaly rules and escalation
src/gridscale_audit/         models, cleaning, auditor, anomalies, excel_exporter, summarizer
tests/                       unit tests per module + end-to-end holdout test over all 3 brands
app.py                       Streamlit UI
```

## Synthetic data and planted issues

| Brand | Planted issues |
|---|---|
| Apex Dental Group | `APX-004` overpacing (~140%), `APX-007` and `APX-012` call tracking inactive, `APX-010` CPC +85% WoW |
| IronCore Fitness | 3 duplicate rows in `meta_ads.csv`, `ICF-003` and `ICF-009` PAUSED with spend, `ICF-005` and `ICF-013` missing UTM |
| ClearView Home Services | `CVH-006` and `CVH-011` burn > $800 with 0 conversions and 0 calls, `CVH-002` and `CVH-009` geo radius over the limit |

`tests/test_e2e_brands.py` asserts zero false negatives on these issues and no unplanted flags. The data is generated with a fixed seed and committed, so the tests are reproducible.

## Tests

| File | Covers |
|---|---|
| `test_cleaning.py` | normalization, duplicates, negative values, blanks, unknown IDs |
| `test_auditor.py` | every checklist rule, pacing bands and boundaries, window split, division safety |
| `test_anomalies.py` | CPC/CPA thresholds, burn threshold, call-drop grading, undefined rates |
| `test_excel_exporter.py` | four sheets exist and are non-empty, formulas, fills, number formats |
| `test_e2e_brands.py` | planted-issue holdout across three brands, takeaway length, Gemini fallback |

## Limits

- The Excel workbook uses formulas that Excel calculates on open. Viewers that do not recalculate will show empty formula cells.
- Live Gemini mode is implemented and falls back offline on any error, but it is not exercised in CI.
- Thresholds are constants in code, not per-brand configuration.
