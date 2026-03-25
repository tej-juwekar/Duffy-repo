"""
folder_walker.py — Discovers all week folders under DUFFY_ROOT.

Handles every naming inconsistency found in the actual data:
  • 2026 weeks:     "2-6", "9-13", "16-20", "23-27"
  • 2025 Dec:       "01_12-05_12", "15-19", "22-26", "29 December-2 January"
  • 2025 Nov:       extra nesting "November 2025/" subdirectory
  • Cross-year:     "29 December-2 January"
"""

import json
import logging
import re
from datetime import date, datetime
from pathlib import Path
from typing import Optional

from config import DUFFY_ROOT, STATE_FILE, MONTH_NAMES

logger = logging.getLogger(__name__)


# ── Public API ─────────────────────────────────────────────────────────────────

def find_all_week_folders(root: Path = DUFFY_ROOT) -> list[dict]:
    """Return a list of week-folder descriptors, sorted by start date."""
    weeks = []
    for year_dir in sorted(root.iterdir()):
        if not year_dir.is_dir() or not year_dir.name.isdigit():
            continue
        year = int(year_dir.name)
        _walk_year(year_dir, year, weeks)
    weeks.sort(key=lambda w: w["date_start"])
    logger.info(f"Found {len(weeks)} week folders under {root}")
    return weeks


def get_unprocessed_weeks(all_weeks: list[dict],
                          state_file: Path = STATE_FILE) -> list[dict]:
    """Return weeks that haven't been processed yet."""
    processed = _load_state(state_file)
    unprocessed = [w for w in all_weeks
                   if str(w["folder_path"]) not in processed]
    logger.info(f"{len(unprocessed)} unprocessed week(s) found "
                f"(total: {len(all_weeks)}, done: {len(processed)})")
    return unprocessed


def mark_week_processed(week: dict, state_file: Path = STATE_FILE) -> None:
    """Record a week as processed in the state file."""
    processed = _load_state(state_file)
    key = str(week["folder_path"])
    processed[key] = {
        "week_label":  week["week_label"],
        "date_start":  week["date_start"].isoformat(),
        "processed_at": datetime.now().isoformat(timespec="seconds"),
    }
    state_file.parent.mkdir(parents=True, exist_ok=True)
    state_file.write_text(json.dumps(processed, indent=2), encoding="utf-8")
    logger.debug(f"Marked processed: {week['week_label']}")


# ── Internal helpers ───────────────────────────────────────────────────────────

def _walk_year(year_dir: Path, year: int, weeks: list[dict]) -> None:
    for month_dir in sorted(year_dir.iterdir()):
        if not month_dir.is_dir():
            continue
        month_num = _parse_month_dir(month_dir.name)
        if month_num is None:
            continue
        # Flatten any extra nesting (e.g. "November 2025/" inside "November/")
        actual_month_dir = _resolve_month_dir(month_dir)
        for week_dir in sorted(actual_month_dir.iterdir()):
            if not week_dir.is_dir():
                continue
            if not _contains_pdfs(week_dir):
                continue
            week = _build_week_descriptor(week_dir, year, month_num)
            if week:
                weeks.append(week)


def _resolve_month_dir(month_dir: Path) -> Path:
    """Handle the extra 'November 2025/' nesting layer."""
    subdirs = [d for d in month_dir.iterdir() if d.is_dir()]
    if len(subdirs) == 1:
        # Check if the single subdir looks like "MonthName YYYY"
        sub = subdirs[0]
        parts = sub.name.split()
        if len(parts) == 2 and parts[0].lower() in MONTH_NAMES and parts[1].isdigit():
            logger.debug(f"Extra nesting detected, using: {sub}")
            return sub
    return month_dir


def _contains_pdfs(folder: Path) -> bool:
    return any(folder.glob("*.pdf")) or any(folder.glob("*.PDF"))


def _parse_month_dir(name: str) -> Optional[int]:
    """Return month number from directory name like 'November', 'December', etc."""
    return MONTH_NAMES.get(name.strip().lower())


def _build_week_descriptor(week_dir: Path, year: int, month_num: int) -> Optional[dict]:
    """
    Build a week descriptor dict, inferring dates from folder name.
    Falls back to parent month + year if parsing fails.
    """
    folder_name = week_dir.name
    start, end = _parse_week_folder_name(folder_name, year, month_num)

    if start is None:
        logger.warning(f"Could not parse date from folder: {week_dir}")
        # Use a fallback so we don't skip the folder entirely
        start = date(year, month_num, 1)
        end   = start
        label = f"{year}/{month_num:02d}/{folder_name}"
    else:
        label = f"{start.strftime('%d %b %Y')} to {end.strftime('%d %b %Y')}"

    return {
        "folder_path": week_dir,
        "date_start":  start,
        "date_end":    end,
        "week_label":  label,
        "year":        year,
        "month":       month_num,
    }


def _parse_week_folder_name(name: str, year: int, month_num: int
                            ) -> tuple[Optional[date], Optional[date]]:
    """
    Parse the many naming conventions into (start_date, end_date).

    Handled patterns:
      "2-6"                       → day range, same month
      "9-13"                      → day range, same month
      "15-19"                     → day range, same month
      "22-26"                     → day range, same month
      "01_12-05_12"               → DD_MM-DD_MM
      "08_12-12_12"               → DD_MM-DD_MM
      "03_11-07_11"               → DD_MM-DD_MM
      "29 December-2 January"     → cross-year boundary
    """
    name = name.strip()

    # Pattern: "DD_MM-DD_MM"  (e.g. "01_12-05_12")
    m = re.fullmatch(r"(\d{1,2})_(\d{1,2})-(\d{1,2})_(\d{1,2})", name)
    if m:
        d1, mo1, d2, mo2 = int(m.group(1)), int(m.group(2)), int(m.group(3)), int(m.group(4))
        y2 = year if mo2 >= mo1 else year + 1
        try:
            return date(year, mo1, d1), date(y2, mo2, d2)
        except ValueError:
            pass

    # Pattern: simple day range "2-6", "9-13" (same month & year)
    m = re.fullmatch(r"(\d{1,2})-(\d{1,2})", name)
    if m:
        d1, d2 = int(m.group(1)), int(m.group(2))
        try:
            return date(year, month_num, d1), date(year, month_num, d2)
        except ValueError:
            pass

    # Pattern: "29 December-2 January" (cross-year/cross-month with month names)
    m = re.fullmatch(
        r"(\d{1,2})\s+([A-Za-z]+)\s*-\s*(\d{1,2})\s+([A-Za-z]+)", name)
    if m:
        d1 = int(m.group(1))
        mo1 = MONTH_NAMES.get(m.group(2).lower())
        d2 = int(m.group(3))
        mo2 = MONTH_NAMES.get(m.group(4).lower())
        if mo1 and mo2:
            y2 = year + 1 if mo2 < mo1 else year
            try:
                return date(year, mo1, d1), date(y2, mo2, d2)
            except ValueError:
                pass

    return None, None


def _load_state(state_file: Path) -> dict:
    if state_file.exists():
        try:
            return json.loads(state_file.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            logger.warning(f"Could not read state file {state_file}; starting fresh.")
    return {}
