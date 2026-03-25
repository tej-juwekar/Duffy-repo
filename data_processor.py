"""
data_processor.py — Aggregate extracted PDF data into stats and highlights.
"""

import re
import logging
from datetime import date

import pandas as pd

from config import LARGE_DEV_KEYWORDS, LARGE_DEV_UNIT_THRESHOLD

logger = logging.getLogger(__name__)


# ── Public API ─────────────────────────────────────────────────────────────────

def compute_summary_stats(week_data: dict) -> dict:
    """
    Compute key counts and rates for a single week.

    Returns a dict with:
      received_count, granted_count, refused_count, invalid_count,
      firvalidated_count, further_recd_count, further_reqd_count,
      eis_count, protected_structure_count, approval_rate_pct
    """
    received  = week_data.get("received",      [])
    granted   = week_data.get("granted",       [])
    refused   = week_data.get("refused",       [])
    invalid   = week_data.get("invalid",       [])
    firval    = week_data.get("firvalidated",  [])
    f_recd    = week_data.get("further_recd",  [])
    f_reqd    = week_data.get("further_reqd",  [])

    eis_count  = sum(1 for r in received if _flag_yes(r.get("eis", "")))
    prot_count = sum(1 for r in received if _flag_yes(r.get("protected_structure", "")))

    total_decided = len(granted) + len(refused)
    approval_rate = round(len(granted) / total_decided * 100, 1) if total_decided else 0.0

    return {
        "received_count":            len(received),
        "granted_count":             len(granted),
        "refused_count":             len(refused),
        "invalid_count":             len(invalid),
        "firvalidated_count":        len(firval),
        "further_recd_count":        len(f_recd),
        "further_reqd_count":        len(f_reqd),
        "eis_count":                 eis_count,
        "protected_structure_count": prot_count,
        "approval_rate_pct":         approval_rate,
    }


def identify_highlights(week_data: dict) -> list[dict]:
    """
    Scan applications and flag notable ones.

    Flags applied:
      EIS_REQUIRED       — EIS field == Y
      PROTECTED_STRUCTURE — Protected Structure field == Y
      LARGE_DEVELOPMENT  — description mentions many units / large-scale keywords
      REFUSED            — application was refused (from the refused list)
    """
    highlights: list[dict] = []

    for row in week_data.get("received", []):
        flags = []
        if _flag_yes(row.get("eis", "")):
            flags.append("EIS Required")
        if _flag_yes(row.get("protected_structure", "")):
            flags.append("Protected Structure")
        if _is_large_development(row.get("description", "")):
            flags.append("Large Development")
        if flags:
            highlights.append({
                "file_number": row.get("file_number", ""),
                "applicant":   row.get("applicant", ""),
                "app_type":    row.get("app_type", ""),
                "date":        row.get("date_received", ""),
                "description": row.get("description", ""),
                "flags":       ", ".join(flags),
                "source":      "Received",
            })

    for row in week_data.get("refused", []):
        highlights.append({
            "file_number": row.get("file_number", ""),
            "applicant":   row.get("applicant", ""),
            "app_type":    row.get("app_type", ""),
            "date":        row.get("date_received", row.get("mo_date", "")),
            "description": row.get("description", ""),
            "flags":       "Refused",
            "source":      "Refused",
        })

    return highlights


def build_master_dataframe(all_week_results: list[dict]) -> dict[str, pd.DataFrame]:
    """
    Combine data from all processed weeks into DataFrames keyed by PDF type.

    Each result dict has shape:
      {"week": <week descriptor>, "data": <week_data dict>}
    """
    collector: dict[str, list[dict]] = {}

    for result in all_week_results:
        week   = result["week"]
        data   = result["data"]
        label  = week["week_label"]
        y      = week["year"]
        mo     = week["month"]

        for pdf_type, rows in data.items():
            enriched = []
            for row in rows:
                r = dict(row)
                r["week_label"]  = label
                r["year"]        = y
                r["month"]       = mo
                r["source_type"] = pdf_type
                enriched.append(r)
            collector.setdefault(pdf_type, []).extend(enriched)

    frames: dict[str, pd.DataFrame] = {}
    for pdf_type, rows in collector.items():
        if rows:
            frames[pdf_type] = pd.DataFrame(rows)

    return frames


def build_summary_dataframe(all_week_results: list[dict]) -> pd.DataFrame:
    """
    One-row-per-week summary table for the Excel Summary sheet.
    """
    rows = []
    for result in all_week_results:
        week  = result["week"]
        stats = result["stats"]
        row = {
            "Week":                    week["week_label"],
            "Year":                    week["year"],
            "Month":                   week["month"],
            "Start Date":              week["date_start"].strftime("%d/%m/%Y"),
            "End Date":                week["date_end"].strftime("%d/%m/%Y"),
            "Received":                stats["received_count"],
            "Granted":                 stats["granted_count"],
            "Refused":                 stats["refused_count"],
            "Invalid":                 stats["invalid_count"],
            "First Validated":         stats["firvalidated_count"],
            "Further Info Received":   stats["further_recd_count"],
            "Further Info Requested":  stats["further_reqd_count"],
            "EIS Required":            stats["eis_count"],
            "Protected Structures":    stats["protected_structure_count"],
            "Approval Rate (%)":       stats["approval_rate_pct"],
        }
        rows.append(row)
    return pd.DataFrame(rows)


# ── Internal helpers ───────────────────────────────────────────────────────────

def _flag_yes(val: str) -> bool:
    return str(val).strip().upper() in ("Y", "YES", "TRUE", "1")


def _is_large_development(description: str) -> bool:
    """
    True if the description mentions a significant number of units/scale.
    Looks for patterns like "238 residential units", "10 apartments", etc.
    Also flags if multiple large-scale keywords appear together.
    """
    if not description:
        return False
    desc_lower = description.lower()

    # Check for number + keyword proximity
    numbers = re.findall(r"\b(\d+)\b", desc_lower)
    for num_str in numbers:
        num = int(num_str)
        if num >= LARGE_DEV_UNIT_THRESHOLD:
            for kw in LARGE_DEV_KEYWORDS:
                if kw in desc_lower:
                    return True

    # Also flag if 3+ keywords appear (even without a large number)
    keyword_hits = sum(1 for kw in LARGE_DEV_KEYWORDS if kw in desc_lower)
    return keyword_hits >= 3
