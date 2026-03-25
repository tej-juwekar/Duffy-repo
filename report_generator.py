"""
report_generator.py — Produce Excel workbook and HTML digest from processed data.
"""

import logging
from datetime import datetime
from pathlib import Path

import pandas as pd
from jinja2 import Environment, FileSystemLoader
from openpyxl import Workbook
from openpyxl.styles import (Alignment, Font, PatternFill, Border, Side,
                              GradientFill)
from openpyxl.utils import get_column_letter

from config import OUTPUT_DIR, TEMPLATE_DIR

logger = logging.getLogger(__name__)

# Colour palette
_HEADER_FILL   = PatternFill("solid", fgColor="1F4E79")   # dark navy
_ALT_FILL      = PatternFill("solid", fgColor="EAF2FF")   # light blue
_HIGHLIGHT_FILL = PatternFill("solid", fgColor="FFF2CC")  # amber
_HEADER_FONT   = Font(bold=True, color="FFFFFF", size=10)
_BODY_FONT     = Font(size=10)
_THIN_BORDER   = Border(
    left=Side(style="thin", color="BFBFBF"),
    right=Side(style="thin", color="BFBFBF"),
    top=Side(style="thin", color="BFBFBF"),
    bottom=Side(style="thin", color="BFBFBF"),
)


# ── Public API ─────────────────────────────────────────────────────────────────

def generate_excel_report(all_week_results: list[dict],
                          master_frames: dict[str, pd.DataFrame],
                          summary_df: pd.DataFrame) -> Path:
    """
    Create an Excel workbook with:
      - Summary sheet (one row per week)
      - Highlights sheet
      - Per-type sheets (Received, Granted, Refused, …)
    Returns the path to the saved file.
    """
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_path  = OUTPUT_DIR / f"planning_report_{timestamp}.xlsx"

    wb = Workbook()
    wb.remove(wb.active)  # remove default blank sheet

    # 1 — Summary sheet
    _write_df_sheet(wb, "Summary", summary_df)

    # 2 — Highlights sheet
    all_highlights = []
    for result in all_week_results:
        week = result["week"]
        for h in result.get("highlights", []):
            row = dict(h)
            row["week_label"] = week["week_label"]
            all_highlights.append(row)
    if all_highlights:
        _write_df_sheet(wb, "Highlights", pd.DataFrame(all_highlights),
                        highlight=True)

    # 3 — Per-type sheets (ordered)
    sheet_order = [
        ("received",      "Received"),
        ("granted",       "Granted"),
        ("refused",       "Refused"),
        ("firvalidated",  "First Validated"),
        ("invalid",       "Invalid"),
        ("further_recd",  "Further Info Recd"),
        ("further_reqd",  "Further Info Reqd"),
        ("section5",      "Section 5"),
        ("section96",     "Section 96"),
        ("telecomms",     "Telecomms"),
        ("scaffolding",   "Scaffolding"),
        ("outdoor",       "Outdoor Furniture"),
        ("finger_post",   "Finger Post"),
    ]
    for key, sheet_name in sheet_order:
        df = master_frames.get(key)
        if df is not None and not df.empty:
            _write_df_sheet(wb, sheet_name, df)

    wb.save(out_path)
    logger.info(f"Excel report saved: {out_path}")
    return out_path


def generate_html_report(all_week_results: list[dict],
                         summary_df: pd.DataFrame) -> Path:
    """
    Render the Jinja2 HTML template and save as a self-contained HTML file.
    Returns the path to the saved file.
    """
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    timestamp   = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_path    = OUTPUT_DIR / f"planning_digest_{timestamp}.html"

    env = Environment(loader=FileSystemLoader(str(TEMPLATE_DIR)),
                      autoescape=True)
    template = env.get_template("weekly_digest.html")

    # Aggregate highlights across all weeks
    all_highlights = []
    for result in all_week_results:
        for h in result.get("highlights", []):
            row = dict(h)
            row["week_label"] = result["week"]["week_label"]
            all_highlights.append(row)

    # Build per-week context
    weeks_context = []
    for result in all_week_results:
        weeks_context.append({
            "label":      result["week"]["week_label"],
            "stats":      result["stats"],
            "received":   result["data"].get("received",    []),
            "granted":    result["data"].get("granted",     []),
            "refused":    result["data"].get("refused",     []),
            "invalid":    result["data"].get("invalid",     []),
            "further_recd": result["data"].get("further_recd", []),
            "further_reqd": result["data"].get("further_reqd", []),
            "telecomms":  result["data"].get("telecomms",   []),
            "scaffolding": result["data"].get("scaffolding", []),
            "outdoor":    result["data"].get("outdoor",     []),
            "finger_post": result["data"].get("finger_post", []),
            "section5":   result["data"].get("section5",    []),
            "section96":  result["data"].get("section96",   []),
        })

    html = template.render(
        generated_at=datetime.now().strftime("%d %b %Y %H:%M"),
        weeks=weeks_context,
        summary_rows=summary_df.to_dict(orient="records"),
        highlights=all_highlights,
        total_weeks=len(all_week_results),
    )

    out_path.write_text(html, encoding="utf-8")
    logger.info(f"HTML report saved: {out_path}")
    return out_path


# ── Excel helpers ──────────────────────────────────────────────────────────────

def _write_df_sheet(wb: Workbook, sheet_name: str, df: pd.DataFrame,
                    highlight: bool = False) -> None:
    """Write a DataFrame to a formatted worksheet."""
    ws = wb.create_sheet(title=sheet_name[:31])  # Excel sheet name limit

    # Drop internal columns that clutter the report
    drop_cols = {"source_type", "month", "year"}
    cols = [c for c in df.columns if c not in drop_cols]
    df   = df[cols]

    # Header row
    for col_idx, col_name in enumerate(df.columns, start=1):
        cell = ws.cell(row=1, column=col_idx, value=_pretty_col(col_name))
        cell.font    = _HEADER_FONT
        cell.fill    = _HEADER_FILL
        cell.border  = _THIN_BORDER
        cell.alignment = Alignment(horizontal="center", vertical="center",
                                   wrap_text=True)

    # Data rows
    for row_idx, row in enumerate(df.itertuples(index=False), start=2):
        fill = _HIGHLIGHT_FILL if highlight else (
            _ALT_FILL if row_idx % 2 == 0 else None)
        for col_idx, value in enumerate(row, start=1):
            cell = ws.cell(row=row_idx, column=col_idx,
                           value=str(value) if value is not None else "")
            cell.font   = _BODY_FONT
            cell.border = _THIN_BORDER
            cell.alignment = Alignment(wrap_text=True, vertical="top")
            if fill:
                cell.fill = fill

    # Auto-width (capped at 60)
    for col_idx, col_name in enumerate(df.columns, start=1):
        col_letter = get_column_letter(col_idx)
        max_len = max(
            len(_pretty_col(col_name)),
            *[len(str(v)) for v in df.iloc[:, col_idx - 1].astype(str)],
        )
        ws.column_dimensions[col_letter].width = min(max_len + 2, 60)

    # Freeze header row + enable filters
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions
    ws.row_dimensions[1].height = 30


def _pretty_col(name: str) -> str:
    """Convert snake_case column key to Title Case label."""
    return name.replace("_", " ").title()
