# Technical Operations Audit Playbook

GridScale AI and all franchise brands (Apex Dental Group, IronCore Fitness, ClearView Home Services) are fictional entities created with synthetic datasets to model multi-location marketing operations and audit workflows.

This playbook is the operator-facing description of the rules in `src/gridscale_audit/`. Every threshold below is a named constant in `auditor.py` or `anomalies.py`. All checks are deterministic Python; no LLM decides a flag.

## 1. Reporting window and definitions

| Term | Definition |
|---|---|
| Reporting window | Earliest to latest date found in the cleaned campaign and call data (the synthetic set is 14 days). |
| Current week | The last 7 days of the window. |
| Prior week | The 7 days before the current week. |
| Prorated budget | `monthly_budget_target × window_days ÷ 30`. For a 14-day window on a $3,000 monthly target, that is $1,400. |
| Pacing % | `actual spend in window ÷ prorated budget`. Undefined (no flag) when the budget is 0. |
| CPC | `spend ÷ clicks`. `None` when clicks = 0. |
| CPA | `spend ÷ conversions`. `None` when conversions = 0. |
| Active spend | Window spend above $100 (used by call-tracking checks). |

## 2. Data cleaning (run before any check)

| Step | Rule | Logged as |
|---|---|---|
| Normalize IDs | `location_id` is stripped and uppercased (`" apx-004 "` → `APX-004`). | — |
| Normalize channels | Uppercased, spaces and hyphens become `_` (`"Google Ads"` → `GOOGLE_ADS`). | — |
| Duplicates | Exact key duplicates on `date + location_id + channel + campaign_id` are removed; the first row is kept. | `AUDIT_DATA_QUALITY` (WARNING) |
| Blank numbers | Blank spend, impressions, clicks, conversions or calls are set to 0. | `AUDIT_DATA_QUALITY` (WARNING) |
| Invalid rows | Negative spend, clicks, conversions or calls, unparseable dates, non-numeric values and unknown `location_id`s are rejected. | `AUDIT_DATA_QUALITY` (WARNING) |

## 3. Multi-Location Audit Checklist

Every location is checked against every rule. A location can carry several flags.

| # | Rule code | Severity | Trigger (all thresholds are inclusive where stated) | Recommended action |
|---|---|---|---|---|
| 1 | `BUDGET_OVERPACING` | CRITICAL | Pacing **> 120%** | Cap daily budgets or lower bids until pacing returns to 100%. |
| 1 | `BUDGET_OVERPACING` | WARNING | Pacing **> 110%** and ≤ 120% | As above. Check for a runaway campaign. |
| 1 | `BUDGET_UNDERPACING` | CRITICAL | Pacing **< 50%** | Check disapprovals, bid caps and budget limits. |
| 1 | `BUDGET_UNDERPACING` | WARNING | Pacing **< 70%** and ≥ 50% | As above. |
| 2 | `MISSING_CALL_TRACKING` | CRITICAL | Brand has `requires_call_tracking = TRUE`, **window spend > $100**, and either `call_tracking_active = FALSE` **or** 0 tracked calls this week while the prior week had **> 10** calls | Re-attach the call-tracking number to the call extension; verify with a test call. |
| 3 | `INVALID_UTM` | WARNING | Any campaign row where `utm_campaign` is blank or does not contain the `location_id` (case-insensitive) | Add UTM templates with the location ID to each final URL; re-tag. |
| 4 | `PAUSED_WITH_SPEND` | CRITICAL | `campaign_status = PAUSED` in config **or** on a platform row, **and** window spend **> $0** | Confirm the pause in the platform; stop serving; review billing. |
| 5 | `GEO_RADIUS_MISMATCH` | WARNING | `configured_radius_miles` **>** `max_allowed_radius_miles` | Reduce targeting radius to the franchise's service area. |

## 4. Performance anomaly detection (week over week)

Current week is compared with prior week. Rates are only judged when both weeks are defined.

| Rule code | Severity | Trigger | Recommended action |
|---|---|---|---|
| `CPC_SPIKE` | WARNING | CPC up **> +40%** WoW, current-week spend **≥ $100** | Review search terms, bids and quality scores. |
| `CPC_SPIKE` | CRITICAL | CPC up **> +75%** WoW, current-week spend **≥ $100** | Pause the highest-cost ad groups until the rate normalizes. |
| `CPA_SPIKE` | WARNING | CPA up **> +40%** WoW, current-week spend **≥ $100**, conversions in both weeks | As above, plus check conversion tracking. |
| `CPA_SPIKE` | CRITICAL | CPA up **> +75%** WoW, same conditions | As above. |
| `ZERO_CONVERSION_BURN` | CRITICAL | Current-week spend **≥ $500**, **0 conversions**, and **0 tracked calls** | Pause search campaigns today; check conversion tracking and the landing page; relaunch with a reduced budget. |
| `CALL_VOLUME_DROP` | WARNING | Prior week ≥ 10 calls and current week down **≥ 50%** | Check the call-tracking number, business hours, listing phone and call extensions. |
| `CALL_VOLUME_DROP` | CRITICAL | As above, down **≥ 75%** | As above, escalate the same day. |

Division safety: zero clicks or zero conversions never raise an error. The affected rate is stored as `None` and the rule is skipped.

## 5. Severity and escalation

| Severity | Meaning | Who acts | When |
|---|---|---|---|
| CRITICAL | Money is being lost or tracking is broken right now. | TAM on call, with the franchise owner informed the same day. | Within the same business day. |
| WARNING | Drift that will cost money or data if left alone. | TAM owns it. | Before the next weekly review. |
| OK | No flag. | — | — |

Escalation path: TAM → Technical Operations lead (if the fix needs platform access or a tracking change) → account owner (if a franchise's budget or contract is affected).

## 6. Weekly operating routine

1. Export the four CSV types for the reporting window (Google Ads, Meta Ads, LinkedIn Ads, call tracking) and refresh `location_config.csv`.
2. Run the app (`streamlit run app.py`), select the brand, and read the takeaway.
3. Work CRITICAL flags first, in the order shown in the Audit_Flags tab.
4. Download the `.xlsx` tracker and share it with the account team. Record the action owner in the tracker.
5. Next week, confirm each CRITICAL flag has cleared before closing it.

## 7. Known limits

- Thresholds are fixed constants, not per-brand settings. Change them in code and this document together.
- The `ZERO_CONVERSION_BURN` rule applies to every brand, including brands without call tracking.
- The live Gemini takeaway narrates precomputed facts only. It never changes a flag or a number.
