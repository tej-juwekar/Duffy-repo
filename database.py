"""
database.py — SQLite persistence layer for all extracted planning data.

Schema:
  applications  — one row per planning application (received/granted/refused/etc.)
  weeks         — one row per processed week (summary stats)
  highlights    — one row per flagged notable application

All tables support full-text search via SQLite FTS5 on description + applicant.
"""

import logging
import sqlite3
from datetime import date, datetime
from pathlib import Path
from typing import Any, Optional

from config import BASE_DIR
from location_extractor import extract_location

logger = logging.getLogger(__name__)

DB_PATH = BASE_DIR / "state" / "planning.db"

# ── Schema ─────────────────────────────────────────────────────────────────────

_DDL = """
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS weeks (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    week_label      TEXT    NOT NULL UNIQUE,
    date_start      TEXT    NOT NULL,
    date_end        TEXT    NOT NULL,
    year            INTEGER NOT NULL,
    month           INTEGER NOT NULL,
    folder_path     TEXT    NOT NULL,
    received_count  INTEGER DEFAULT 0,
    granted_count   INTEGER DEFAULT 0,
    refused_count   INTEGER DEFAULT 0,
    invalid_count   INTEGER DEFAULT 0,
    firval_count    INTEGER DEFAULT 0,
    further_recd    INTEGER DEFAULT 0,
    further_reqd    INTEGER DEFAULT 0,
    eis_count       INTEGER DEFAULT 0,
    prot_struct_count INTEGER DEFAULT 0,
    approval_rate   REAL    DEFAULT 0.0,
    processed_at    TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS applications (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    week_id             INTEGER NOT NULL REFERENCES weeks(id),
    week_label          TEXT    NOT NULL,
    source_type         TEXT    NOT NULL,   -- received / granted / refused / etc.
    file_number         TEXT,
    applicant           TEXT,
    app_type            TEXT,               -- P / R / E
    date_received       TEXT,
    description         TEXT,
    eis                 TEXT    DEFAULT 'N',
    protected_structure TEXT    DEFAULT 'N',
    ipc_licence         TEXT    DEFAULT 'N',
    waste_licence       TEXT    DEFAULT 'N',
    mo_date             TEXT,               -- granted only
    mo_number           TEXT,               -- granted only
    area                TEXT,               -- extracted from description
    address             TEXT,               -- extracted from description
    eircode             TEXT,               -- extracted from description
    year                INTEGER,
    month               INTEGER,
    flags               TEXT    DEFAULT ''  -- comma-separated highlight flags
);

CREATE TABLE IF NOT EXISTS highlights (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    week_id     INTEGER NOT NULL REFERENCES weeks(id),
    week_label  TEXT    NOT NULL,
    file_number TEXT,
    applicant   TEXT,
    app_type    TEXT,
    date        TEXT,
    description TEXT,
    flags       TEXT,
    source      TEXT,
    area        TEXT,
    address     TEXT
);

-- Full-text search index on applications
CREATE VIRTUAL TABLE IF NOT EXISTS applications_fts USING fts5(
    file_number,
    applicant,
    description,
    area,
    address,
    content='applications',
    content_rowid='id'
);

-- Triggers to keep FTS in sync
CREATE TRIGGER IF NOT EXISTS applications_ai AFTER INSERT ON applications BEGIN
  INSERT INTO applications_fts(rowid, file_number, applicant, description, area, address)
  VALUES (new.id, new.file_number, new.applicant, new.description, new.area, new.address);
END;
CREATE TRIGGER IF NOT EXISTS applications_ad AFTER DELETE ON applications BEGIN
  INSERT INTO applications_fts(applications_fts, rowid, file_number, applicant, description, area, address)
  VALUES ('delete', old.id, old.file_number, old.applicant, old.description, old.area, old.address);
END;

CREATE INDEX IF NOT EXISTS idx_app_week     ON applications(week_id);
CREATE INDEX IF NOT EXISTS idx_app_type     ON applications(source_type);
CREATE INDEX IF NOT EXISTS idx_app_area     ON applications(area);
CREATE INDEX IF NOT EXISTS idx_app_year     ON applications(year);
CREATE INDEX IF NOT EXISTS idx_app_month    ON applications(month);
CREATE INDEX IF NOT EXISTS idx_app_applicant ON applications(applicant COLLATE NOCASE);
CREATE INDEX IF NOT EXISTS idx_app_file_no  ON applications(file_number);
"""


# ── Public API ─────────────────────────────────────────────────────────────────

def get_connection() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def initialise_db() -> None:
    """Create tables and indexes if they don't exist."""
    with get_connection() as conn:
        conn.executescript(_DDL)
    logger.info(f"Database ready: {DB_PATH}")


def week_exists(week_label: str) -> bool:
    with get_connection() as conn:
        row = conn.execute(
            "SELECT id FROM weeks WHERE week_label = ?", (week_label,)
        ).fetchone()
    return row is not None


def upsert_week(week: dict, stats: dict) -> int:
    """Insert (or replace) a week record. Returns the week_id."""
    with get_connection() as conn:
        # Delete old data for this week first (match on folder_path — stable key)
        existing = conn.execute(
            "SELECT id FROM weeks WHERE folder_path = ?",
            (str(week["folder_path"]),)
        ).fetchone()
        if existing:
            wid = existing["id"]
            conn.execute("DELETE FROM applications WHERE week_id = ?", (wid,))
            conn.execute("DELETE FROM highlights WHERE week_id = ?", (wid,))
            conn.execute("DELETE FROM weeks WHERE id = ?", (wid,))

        cursor = conn.execute("""
            INSERT INTO weeks
              (week_label, date_start, date_end, year, month, folder_path,
               received_count, granted_count, refused_count, invalid_count,
               firval_count, further_recd, further_reqd,
               eis_count, prot_struct_count, approval_rate, processed_at)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        """, (
            week["week_label"],
            week["date_start"].isoformat(),
            week["date_end"].isoformat(),
            week["year"],
            week["month"],
            str(week["folder_path"]),
            stats["received_count"],
            stats["granted_count"],
            stats["refused_count"],
            stats["invalid_count"],
            stats["firvalidated_count"],
            stats["further_recd_count"],
            stats["further_reqd_count"],
            stats["eis_count"],
            stats["protected_structure_count"],
            stats["approval_rate_pct"],
            datetime.now().isoformat(timespec="seconds"),
        ))
        return cursor.lastrowid


def insert_applications(week_id: int, week: dict,
                        week_data: dict, highlights: list[dict]) -> None:
    """Bulk-insert all application rows for a week, with location extraction."""
    # Build highlight lookup (file_number → flags)
    hl_map: dict[str, str] = {}
    for h in highlights:
        fn = h.get("file_number", "")
        if fn:
            hl_map[fn] = h.get("flags", "")

    rows_to_insert: list[tuple] = []

    for source_type, records in week_data.items():
        for rec in records:
            desc    = rec.get("description", "")
            loc     = extract_location(desc)
            file_no = rec.get("file_number", "")
            rows_to_insert.append((
                week_id,
                week["week_label"],
                source_type,
                file_no,
                rec.get("applicant", ""),
                rec.get("app_type", ""),
                rec.get("date_received", ""),
                desc,
                rec.get("eis", "N") or "N",
                rec.get("protected_structure", "N") or "N",
                rec.get("ipc_licence", "N") or "N",
                rec.get("waste_licence", "N") or "N",
                rec.get("mo_date", ""),
                rec.get("mo_number", ""),
                loc["area"],
                loc["address"],
                loc["eircode"],
                week["year"],
                week["month"],
                hl_map.get(file_no, ""),
            ))

    with get_connection() as conn:
        conn.executemany("""
            INSERT INTO applications
              (week_id, week_label, source_type, file_number, applicant,
               app_type, date_received, description,
               eis, protected_structure, ipc_licence, waste_licence,
               mo_date, mo_number, area, address, eircode,
               year, month, flags)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        """, rows_to_insert)
        logger.info(f"Inserted {len(rows_to_insert)} application rows for "
                    f"week {week['week_label']}")


def insert_highlights(week_id: int, week: dict, highlights: list[dict]) -> None:
    rows = []
    for h in highlights:
        desc = h.get("description", "")
        loc  = extract_location(desc)
        rows.append((
            week_id,
            week["week_label"],
            h.get("file_number", ""),
            h.get("applicant", ""),
            h.get("app_type", ""),
            h.get("date", ""),
            desc,
            h.get("flags", ""),
            h.get("source", ""),
            loc["area"],
            loc["address"],
        ))
    with get_connection() as conn:
        conn.executemany("""
            INSERT INTO highlights
              (week_id, week_label, file_number, applicant, app_type,
               date, description, flags, source, area, address)
            VALUES (?,?,?,?,?,?,?,?,?,?,?)
        """, rows)


def persist_week_result(week: dict, week_data: dict,
                        stats: dict, highlights: list[dict]) -> None:
    """Full persistence of one week's data to the database."""
    week_id = upsert_week(week, stats)
    insert_applications(week_id, week, week_data, highlights)
    insert_highlights(week_id, week, highlights)
    logger.info(f"Persisted to DB: {week['week_label']} (week_id={week_id})")
