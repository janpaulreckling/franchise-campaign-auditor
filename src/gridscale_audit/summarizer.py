"""Account Team Takeaway: 3-5 sentences per brand.

Two modes:
- offline (default, deterministic, zero cost): template built only from the precomputed report.
- gemini (optional): set GEMINI_API_KEY. The model only *narrates* facts that Python already
  computed; it never calculates or decides a threshold. Any failure falls back to offline.

GEMINI_MODEL overrides the model (default: gemini-2.5-flash).
"""

from __future__ import annotations

import os
import re
from collections import Counter
from typing import Literal, Optional

from .models import BrandAuditReport, Severity

DEFAULT_GEMINI_MODEL = "gemini-2.5-flash"
Mode = Literal["auto", "offline", "gemini"]


def count_sentences(text: str) -> int:
    parts = [p for p in re.split(r"(?<=[.!?])\s+", text.strip()) if p]
    return len(parts)


def _money(value: float) -> str:
    return f"${value:,.0f}"


def offline_takeaway(report: BrandAuditReport) -> str:
    """Deterministic 3-5 sentence takeaway built from the report facts only."""
    locations = len(report.metrics)
    calls_clause = f" and {report.total_calls:,} tracked calls" if report.total_calls else ""
    s1 = (
        f"{report.brand} spent {_money(report.total_spend)} across {locations} locations from "
        f"{report.window_start:%b %d} to {report.window_end:%b %d}, producing "
        f"{report.total_conversions:,.0f} conversions{calls_clause}."
    )
    if report.critical_count or report.warning_count:
        s2 = f"The audit checklist and anomaly rules raised {report.critical_count} CRITICAL and {report.warning_count} WARNING flags."
    else:
        s2 = "The audit checklist and anomaly rules raised no CRITICAL or WARNING flags this window."

    counts = Counter(f.rule_code for f in report.flags)
    if counts:
        top = ", ".join(f"{rule} ({n})" for rule, n in counts.most_common(3))
        s3 = f"The most frequent rules were {top}."
    else:
        s3 = "No rule fired, so pacing, tracking, targeting and UTM hygiene are within thresholds."

    criticals = [f for f in report.flags if f.severity == Severity.CRITICAL]
    if criticals:
        first = criticals[0]
        s4 = f"Priority one is {first.location_id} ({first.rule_code}): {first.recommended_action.rstrip('.')}."
    elif report.warning_count:
        s4 = "Priority is to clear the WARNING items in the Audit_Flags tab before the next weekly review."
    else:
        s4 = "Keep the weekly cadence and re-run the audit after the next data export."

    sentences = [s1, s2, s3, s4]
    if report.data_quality:
        issues = sum(d.count for d in report.data_quality)
        sentences.append(f"Cleaning logged {issues} data-quality issue(s), which were corrected before scoring.")
    return " ".join(sentences)


def _facts_block(report: BrandAuditReport) -> str:
    lines = [
        f"Brand: {report.brand}",
        f"Window: {report.window_start} to {report.window_end} ({report.window_days} days)",
        f"Total spend: {_money(report.total_spend)}; conversions: {report.total_conversions:,.0f}; tracked calls: {report.total_calls:,}",
        f"CRITICAL flags: {report.critical_count}; WARNING flags: {report.warning_count}",
    ]
    for f in report.flags[:12]:
        lines.append(f"- {f.severity.value} {f.location_id} {f.rule_code}: {f.details}")
    return "\n".join(lines)


def gemini_takeaway(report: BrandAuditReport, api_key: str, model: Optional[str] = None) -> str:
    """Call Gemini to narrate precomputed facts. Raises on any failure."""
    from google import genai  # imported lazily so offline runs need no SDK

    client = genai.Client(api_key=api_key)
    prompt = (
        "You write a 3-5 sentence takeaway for an account team about a franchise marketing audit. "
        "Use ONLY the facts below. Do not compute, estimate or add numbers. No bullet points, no headings.\n\n" + _facts_block(report)
    )
    response = client.models.generate_content(model=model or os.environ.get("GEMINI_MODEL", DEFAULT_GEMINI_MODEL), contents=prompt)
    text = (getattr(response, "text", None) or "").strip()
    if not 3 <= count_sentences(text) <= 5:
        raise ValueError(f"Gemini takeaway has {count_sentences(text)} sentences; expected 3-5")
    return text


def get_takeaway(report: BrandAuditReport, mode: Mode = "auto") -> tuple[str, str]:
    """Return (text, mode_used). 'auto' uses Gemini only when GEMINI_API_KEY is set."""
    if mode == "offline":
        return offline_takeaway(report), "offline"
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if mode == "gemini" and not api_key:
        return offline_takeaway(report), "offline"
    if api_key and mode in {"auto", "gemini"}:
        try:
            return gemini_takeaway(report, api_key), "gemini"
        except Exception:  # noqa: BLE001 - any SDK/network/format problem falls back offline
            return offline_takeaway(report), "offline"
    return offline_takeaway(report), "offline"
