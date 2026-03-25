"""
pdf_extractor.py — Extract structured table data from planning permission PDFs.

Uses pdfplumber with a "lines" strategy first, then a "text" fallback.
Handles multi-page tables (deduplicates repeated header rows).
Gracefully skips missing or unparseable PDFs.
"""

import logging
import re
from pathlib import Path
from typing import Optional

import pdfplumber

from config import COLUMN_MAP, PDF_PATTERNS

logger = logging.getLogger(__name__)

# ── pdfplumber table-extraction settings ──────────────────────────────────────
_SETTINGS_LINES = {
    "vertical_strategy":   "lines",
    "horizontal_strategy": "lines",
    "snap_tolerance":      5,
    "join_tolerance":      3,
    "edge_min_length":     10,
    "min_words_vertical":  1,
}
_SETTINGS_TEXT = {
    "vertical_strategy":   "text",
    "horizontal_strategy": "lines",
    "snap_tolerance":      5,
    "join_tolerance":      3,
}


# ── Public API ─────────────────────────────────────────────────────────────────

def extract_all_week_pdfs(week_folder: Path) -> dict[str, list[dict]]:
    """
    Extract tables from all 13 PDF types in a week folder.
    Returns dict keyed by PDF type (see config.PDF_PATTERNS).
    Missing PDFs are logged and return an empty list.
    """
    result: dict[str, list[dict]] = {}
    for key in PDF_PATTERNS:
        pdf_path = find_pdf_in_folder(week_folder, key)
        if pdf_path is None:
            logger.debug(f"[{week_folder.name}] No PDF found for type '{key}'")
            result[key] = []
        else:
            rows = extract_planning_table(pdf_path, pdf_type=key)
            result[key] = rows
            logger.info(f"[{week_folder.name}] '{key}': {len(rows)} rows from {pdf_path.name}")
    return result


def find_pdf_in_folder(folder: Path, pattern_key: str) -> Optional[Path]:
    """
    Find the best matching PDF for a given pattern key.
    Uses case-insensitive substring matching against PDF_PATTERNS.
    Ignores duplicate "(1)", "(2)" files (prefers the un-suffixed original).
    """
    patterns = PDF_PATTERNS.get(pattern_key, [])
    candidates = list(folder.glob("*.pdf")) + list(folder.glob("*.PDF"))

    matched: list[Path] = []
    for pdf in candidates:
        name_lower = pdf.stem.lower()
        for pat in patterns:
            if pat.lower() in name_lower:
                matched.append(pdf)
                break  # one match per file is enough

    if not matched:
        return None

    # Prefer files without "(1)", "(2)" suffixes
    clean = [p for p in matched if not re.search(r"\(\d+\)", p.stem)]
    return (clean or matched)[0]


def extract_planning_table(pdf_path: Path, pdf_type: str = "") -> list[dict]:
    """
    Open a PDF and extract all table rows as a list of dicts.
    Header row is detected once; rows on subsequent pages that repeat the
    header are skipped.
    Returns [] if extraction yields nothing useful.
    """
    try:
        with pdfplumber.open(pdf_path) as pdf:
            all_rows = _extract_rows(pdf, _SETTINGS_LINES)
            if not all_rows:
                # Fallback to text-based column detection
                all_rows = _extract_rows(pdf, _SETTINGS_TEXT)
    except Exception as exc:
        logger.error(f"Failed to open/parse {pdf_path}: {exc}")
        return []

    if not all_rows:
        logger.warning(f"No table data extracted from {pdf_path.name}")
        return []

    cleaned = _normalise_rows(all_rows)
    return cleaned


# ── Internal helpers ───────────────────────────────────────────────────────────

def _extract_rows(pdf: pdfplumber.PDF, settings: dict) -> list[list]:
    """
    Iterate pages, extract tables, merge into a single row list.
    Detects the header row from page 1 and deduplicates it on subsequent pages.
    """
    all_rows: list[list] = []
    header: Optional[list] = None

    for page_num, page in enumerate(pdf.pages):
        tables = page.extract_tables(table_settings=settings)
        if not tables:
            continue

        for table in tables:
            if not table:
                continue

            rows = [_clean_cells(row) for row in table if row]

            # Detect header from the first non-empty row of page 1
            if header is None:
                for i, row in enumerate(rows):
                    if _looks_like_header(row):
                        header = row
                        all_rows.extend(rows[i:])  # include header + data
                        break
                else:
                    all_rows.extend(rows)
            else:
                # Skip rows that duplicate the header
                for row in rows:
                    if _is_duplicate_header(row, header):
                        continue
                    all_rows.append(row)

    return all_rows


def _clean_cells(row: list) -> list:
    """Strip whitespace and collapse newlines within each cell."""
    cleaned = []
    for cell in row:
        if cell is None:
            cleaned.append("")
        else:
            # Collapse internal newlines + extra spaces
            val = re.sub(r"\s+", " ", str(cell)).strip()
            cleaned.append(val)
    return cleaned


def _looks_like_header(row: list) -> bool:
    """Heuristic: a row is a header if it contains known column name fragments."""
    header_fragments = [
        "file", "applicant", "app", "date", "description",
        "location", "eis", "prot", "ipc", "waste", "decision",
        "cert", "m.o", "number", "type",
    ]
    text = " ".join(str(c).lower() for c in row if c)
    hits = sum(1 for frag in header_fragments if frag in text)
    return hits >= 2


def _is_duplicate_header(row: list, header: list) -> bool:
    """True if row matches the known header (same cells, ignoring case/spaces)."""
    if len(row) != len(header):
        return False
    return all(
        _norm(a) == _norm(b) for a, b in zip(row, header)
    )


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", str(s).lower()).strip()


def _normalise_rows(raw_rows: list[list]) -> list[dict]:
    """
    Convert the raw 2-D list into a list of dicts using COLUMN_MAP.
    Skips the header row and any completely empty rows.
    """
    if not raw_rows:
        return []

    # Find the header row (first row matching _looks_like_header)
    header_idx = None
    for i, row in enumerate(raw_rows):
        if _looks_like_header(row):
            header_idx = i
            break

    if header_idx is None:
        logger.warning("Could not identify header row; skipping normalisation.")
        return []

    raw_header = raw_rows[header_idx]
    mapped_keys = [_map_column(h) for h in raw_header]

    records: list[dict] = []
    for row in raw_rows[header_idx + 1:]:
        if all(c == "" for c in row):
            continue  # skip blank rows
        # Pad / trim row to match header length
        row = (row + [""] * len(mapped_keys))[: len(mapped_keys)]
        record = {k: v for k, v in zip(mapped_keys, row)}
        # Must have at least a file_number or description to be meaningful
        if record.get("file_number") or record.get("description"):
            # Skip legal/notice boilerplate rows — check all key text fields
            if any(_is_boilerplate(record.get(f, "")) for f in
                   ("file_number", "applicant", "description")):
                continue
            records.append(record)

    return records


def _is_boilerplate(text: str) -> bool:
    """True if the text looks like a legal notice or section header, not a real record."""
    # Use specific multi-word phrases that only appear in notices, never in real data
    boilerplate_fragments = [
        "section 34 of",           # "section 34 of the Planning Acts"
        "data protection act",
        "personal details of",
        "freedom of information",
        "g a p p l i c a t i o n", # spaced-out header text
        "ceived from",             # "RECEIVED FROM [date]" in page headers
        "may be granted or refused",
        "cts 1988",                # Data Protection Acts 1988
        "a p p l i c a t i o n s",
    ]
    t = text.lower()
    return any(f in t for f in boilerplate_fragments)


def _map_column(raw: str) -> str:
    """Map a raw header cell to a clean key via COLUMN_MAP; fallback to slug."""
    key = re.sub(r"\s+", " ", raw.lower()).strip().rstrip(".")
    if key in COLUMN_MAP:
        return COLUMN_MAP[key]
    # Try partial match
    for k, v in COLUMN_MAP.items():
        if k in key or key in k:
            return v
    # Fallback: snake_case slug
    return re.sub(r"[^a-z0-9]+", "_", key).strip("_")
