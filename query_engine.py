"""
query_engine.py — Structured query interface for the planning database.

Designed to be called by an AI agent (Phase 2). Every function returns
clean Python dicts/lists — no raw SQL needed by the agent.

Example questions this enables:
  "How many applications did O'Malley Construction submit in 2026?"
  "Which areas had the most applications in December 2025?"
  "List all refused applications in Salthill"
  "Show me all EIS-required applications"
  "What large developments are planned near Ballymoneen Road?"
  "What is the approval rate by month?"
"""

import logging
import sqlite3
from typing import Any, Optional

from database import get_connection

logger = logging.getLogger(__name__)


# ── Core search ────────────────────────────────────────────────────────────────

def search_applications(
    keyword: Optional[str] = None,
    applicant: Optional[str] = None,
    area: Optional[str] = None,
    source_type: Optional[str] = None,   # received / granted / refused / etc.
    app_type: Optional[str] = None,       # P / R / E
    year: Optional[int] = None,
    month: Optional[int] = None,
    eis_only: bool = False,
    protected_structure_only: bool = False,
    flags: Optional[str] = None,
    limit: int = 50,
) -> list[dict]:
    """
    Flexible application search. Combine any filters.
    keyword searches across applicant + description + area + address (FTS).
    """
    params: list[Any] = []
    where_clauses: list[str] = []

    # Full-text search via FTS5
    if keyword:
        where_clauses.append(
            "a.id IN (SELECT rowid FROM applications_fts WHERE applications_fts MATCH ?)"
        )
        params.append(keyword)

    if applicant:
        where_clauses.append("a.applicant LIKE ?")
        params.append(f"%{applicant}%")

    if area:
        where_clauses.append("a.area LIKE ?")
        params.append(f"%{area}%")

    if source_type:
        where_clauses.append("a.source_type = ?")
        params.append(source_type)

    if app_type:
        where_clauses.append("a.app_type = ?")
        params.append(app_type.upper())

    if year:
        where_clauses.append("a.year = ?")
        params.append(year)

    if month:
        where_clauses.append("a.month = ?")
        params.append(month)

    if eis_only:
        where_clauses.append("UPPER(a.eis) = 'Y'")

    if protected_structure_only:
        where_clauses.append("UPPER(a.protected_structure) = 'Y'")

    if flags:
        where_clauses.append("a.flags LIKE ?")
        params.append(f"%{flags}%")

    where_sql = ("WHERE " + " AND ".join(where_clauses)) if where_clauses else ""
    params.append(limit)

    sql = f"""
        SELECT a.file_number, a.applicant, a.app_type, a.source_type,
               a.date_received, a.description, a.area, a.address, a.eircode,
               a.eis, a.protected_structure, a.mo_date, a.mo_number,
               a.week_label, a.year, a.month, a.flags
        FROM applications a
        {where_sql}
        ORDER BY a.year DESC, a.month DESC, a.date_received DESC
        LIMIT ?
    """
    with get_connection() as conn:
        rows = conn.execute(sql, params).fetchall()
    return [dict(r) for r in rows]


# ── Aggregations ───────────────────────────────────────────────────────────────

def get_applications_by_area(
    year: Optional[int] = None,
    month: Optional[int] = None,
    source_type: str = "received",
    top_n: int = 15,
) -> list[dict]:
    """Return application counts grouped by area, most active first."""
    params: list[Any] = [source_type]
    where = ["source_type = ?"]
    if year:
        where.append("year = ?")
        params.append(year)
    if month:
        where.append("month = ?")
        params.append(month)
    params.append(top_n)

    sql = f"""
        SELECT area,
               COUNT(*) as total,
               SUM(CASE WHEN UPPER(eis) = 'Y' THEN 1 ELSE 0 END) as eis_count,
               SUM(CASE WHEN UPPER(protected_structure) = 'Y' THEN 1 ELSE 0 END) as prot_count
        FROM applications
        WHERE {" AND ".join(where)}
        GROUP BY area
        ORDER BY total DESC
        LIMIT ?
    """
    with get_connection() as conn:
        rows = conn.execute(sql, params).fetchall()
    return [dict(r) for r in rows]


def get_applications_by_applicant(
    year: Optional[int] = None,
    source_type: Optional[str] = None,
    top_n: int = 15,
) -> list[dict]:
    """Return application counts grouped by applicant name."""
    params: list[Any] = []
    where: list[str] = []
    if year:
        where.append("year = ?")
        params.append(year)
    if source_type:
        where.append("source_type = ?")
        params.append(source_type)
    params.append(top_n)

    where_sql = ("WHERE " + " AND ".join(where)) if where else ""
    sql = f"""
        SELECT applicant,
               COUNT(*) as total_applications,
               GROUP_CONCAT(DISTINCT source_type) as types,
               GROUP_CONCAT(DISTINCT area) as areas
        FROM applications
        {where_sql}
        GROUP BY LOWER(applicant)
        ORDER BY total_applications DESC
        LIMIT ?
    """
    with get_connection() as conn:
        rows = conn.execute(sql, params).fetchall()
    return [dict(r) for r in rows]


def get_monthly_summary() -> list[dict]:
    """Return week-level summary stats for trend analysis."""
    sql = """
        SELECT week_label, date_start, date_end, year, month,
               received_count, granted_count, refused_count,
               invalid_count, eis_count, prot_struct_count, approval_rate
        FROM weeks
        ORDER BY date_start ASC
    """
    with get_connection() as conn:
        rows = conn.execute(sql).fetchall()
    return [dict(r) for r in rows]


def get_approval_rate_by_area(year: Optional[int] = None) -> list[dict]:
    """Compare approval vs refusal rates across areas."""
    params: list[Any] = []
    where: list[str] = []
    if year:
        where.append("year = ?")
        params.append(year)

    area_filter = ("WHERE " + " AND ".join(where)) if where else ""

    sql = f"""
        SELECT area,
               SUM(CASE WHEN source_type='granted' THEN 1 ELSE 0 END) as granted,
               SUM(CASE WHEN source_type='refused' THEN 1 ELSE 0 END) as refused,
               SUM(CASE WHEN source_type='received' THEN 1 ELSE 0 END) as received,
               ROUND(
                 100.0 * SUM(CASE WHEN source_type='granted' THEN 1 ELSE 0 END)
                 / NULLIF(
                     SUM(CASE WHEN source_type='granted' THEN 1 ELSE 0 END)
                   + SUM(CASE WHEN source_type='refused' THEN 1 ELSE 0 END), 0
                 ), 1
               ) as approval_rate_pct
        FROM applications
        {area_filter}
        GROUP BY area
        HAVING received > 1
        ORDER BY received DESC
    """
    with get_connection() as conn:
        rows = conn.execute(sql, params).fetchall()
    return [dict(r) for r in rows]


def get_highlights(
    flag_type: Optional[str] = None,   # "EIS Required" / "Protected Structure" / "Large Development" / "Refused"
    area: Optional[str] = None,
    year: Optional[int] = None,
    limit: int = 50,
) -> list[dict]:
    """Return notable/flagged applications."""
    params: list[Any] = []
    where: list[str] = []
    if flag_type:
        where.append("flags LIKE ?")
        params.append(f"%{flag_type}%")
    if area:
        where.append("area LIKE ?")
        params.append(f"%{area}%")
    if year:
        where.append("week_label LIKE ?")
        params.append(f"%{year}%")
    params.append(limit)

    where_sql = ("WHERE " + " AND ".join(where)) if where else ""
    sql = f"""
        SELECT week_label, file_number, applicant, app_type,
               date, description, flags, source, area, address
        FROM highlights
        {where_sql}
        ORDER BY week_label DESC
        LIMIT ?
    """
    with get_connection() as conn:
        rows = conn.execute(sql, params).fetchall()
    return [dict(r) for r in rows]


def get_database_stats() -> dict:
    """High-level database overview — useful as an AI agent entry point."""
    with get_connection() as conn:
        total_apps  = conn.execute("SELECT COUNT(*) FROM applications").fetchone()[0]
        total_weeks = conn.execute("SELECT COUNT(*) FROM weeks").fetchone()[0]
        total_hl    = conn.execute("SELECT COUNT(*) FROM highlights").fetchone()[0]
        received    = conn.execute(
            "SELECT COUNT(*) FROM applications WHERE source_type='received'"
        ).fetchone()[0]
        granted     = conn.execute(
            "SELECT COUNT(*) FROM applications WHERE source_type='granted'"
        ).fetchone()[0]
        refused     = conn.execute(
            "SELECT COUNT(*) FROM applications WHERE source_type='refused'"
        ).fetchone()[0]
        eis_count   = conn.execute(
            "SELECT COUNT(*) FROM applications WHERE UPPER(eis)='Y' AND source_type='received'"
        ).fetchone()[0]
        prot_count  = conn.execute(
            "SELECT COUNT(*) FROM applications WHERE UPPER(protected_structure)='Y'"
        ).fetchone()[0]
        date_range  = conn.execute(
            "SELECT MIN(date_start), MAX(date_end) FROM weeks"
        ).fetchone()
        top_areas   = conn.execute("""
            SELECT area, COUNT(*) as n FROM applications
            WHERE source_type='received' GROUP BY area ORDER BY n DESC LIMIT 5
        """).fetchall()

    return {
        "total_applications":     total_apps,
        "total_weeks":            total_weeks,
        "total_highlights":       total_hl,
        "received":               received,
        "granted":                granted,
        "refused":                refused,
        "eis_required":           eis_count,
        "protected_structures":   prot_count,
        "data_from":              date_range[0],
        "data_to":                date_range[1],
        "top_areas_by_activity":  [dict(r) for r in top_areas],
    }
