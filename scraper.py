"""
scraper.py — Automated PDF downloader for Galway City Council weekly planning lists.

The planning files page (https://files.galwaycity.ie/gccplanninglists/) is
powered by filegator — an open-source PHP file manager with a documented REST
API.  No browser / Playwright is needed; three plain HTTP calls are enough:

  GET  /?r=/getuser                       → authenticate, get CSRF token
  POST /?r=/getdir   {"dir": "/path"}     → list directory contents (JSON)
  GET  /?r=/download&path=<b64(path)>     → download a file

Week folder names on the server use full date strings like
  "02.03.2026-06.03.2026" or "05.01.2026 to 09.01.2026"
These are normalised to the simple "D-D" format ("2-6", "5-9") that
folder_walker.py already understands.

Usage:
    python scraper.py                  # Download new weeks only
    python scraper.py --list           # Print what's available (no download)
    python scraper.py --force          # Re-download everything
    python scraper.py --all            # Scan all years (first cloud setup)
"""

import argparse
import base64
import logging
import re
import sys
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import quote

try:
    import requests as _req
except ImportError:
    print("ERROR: requests not installed.  Run: pip install requests")
    sys.exit(1)

from config import DUFFY_ROOT

# ── Constants ─────────────────────────────────────────────────────────────────

PLANNING_LISTS_URL = "https://files.galwaycity.ie/gccplanninglists/"

# Only scan months within the last N months from today
LOOKBACK_MONTHS = 3

# PDF filename substrings that identify planning-related documents
KNOWN_PDF_SUBSTRINGS = [
    "planning applications received",
    "planning applications granted",
    "planning applications refused",
    "firvalidated",
    "invalid applications",
    "further information received",
    "further information requested",
    "section 5",
    "section 96",
    "finger post",
    "outdoor furniture",
    "scaffolding",
    "telecommunications",
    "received  applications",   # November typo variant
]

MONTH_NAMES = {
    "january": 1,   "february": 2,  "march": 3,    "april": 4,
    "may": 5,       "june": 6,      "july": 7,     "august": 8,
    "september": 9, "october": 10,  "november": 11, "december": 12,
}

# ── Logging ───────────────────────────────────────────────────────────────────

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s  %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
    stream=sys.stdout,
)
logger = logging.getLogger(__name__)


# ── Public entry point ────────────────────────────────────────────────────────

def run_scraper(list_only: bool = False, force: bool = False,
                all_history: bool = False) -> list[Path]:
    """
    Main entry point.
    Returns list of newly downloaded PDF paths (empty if list_only=True).

    all_history=True removes the LOOKBACK_MONTHS limit — use once on first
    cloud server setup to scrape everything from 2023 onwards.
    """
    logger.info("=" * 60)
    logger.info("Galway City Council – Planning Lists Scraper")
    logger.info(f"Target: {PLANNING_LISTS_URL}")
    logger.info("=" * 60)

    lookback = None if all_history else LOOKBACK_MONTHS
    if all_history:
        logger.info("--all flag set: scanning ALL available years (no lookback limit)")

    pdf_links = _discover_pdf_links(lookback_months=lookback)

    if not pdf_links:
        logger.warning("No PDF links found on the planning lists page.")
        logger.warning("The page structure may have changed — check the URL manually.")
        return []

    logger.info(f"Found {len(pdf_links)} planning PDF(s) on the website.")

    if list_only:
        for link in pdf_links:
            print(f"  {link['url'][:80]}…")
            print(f"    filename : {link['filename']}")
            print(f"    year     : {link['year']}")
            print(f"    month    : {link['month_name']}")
            print(f"    week     : {link['week_range']}")
        return []

    to_download = pdf_links if force else _filter_new(pdf_links)
    logger.info(f"PDFs to download: {len(to_download)} "
                f"({'forced re-download' if force else 'new only'})")

    if not to_download:
        logger.info("Nothing new to download. Pipeline is up to date.")
        return []

    downloaded = _download_pdfs(to_download)
    logger.info(f"Download complete: {len(downloaded)} file(s) saved.")
    return downloaded


# ── Filegator API helpers ─────────────────────────────────────────────────────

def _auth_session() -> "_req.Session":
    """
    Authenticate with the filegator API.

    Sends GET /?r=/getuser which returns:
      - A session cookie ('filegator') used for all subsequent requests.
      - An 'X-CSRF-Token' response header required on all POST/GET API calls.

    Returns a requests.Session pre-configured with both.
    """
    sess = _req.Session()
    sess.headers.update({
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
        ),
        "X-Requested-With": "XMLHttpRequest",
        "Referer": PLANNING_LISTS_URL,
    })
    r = sess.get(PLANNING_LISTS_URL + "?r=/getuser", timeout=20)
    r.raise_for_status()
    token = r.headers.get("X-CSRF-Token") or r.headers.get("x-csrf-token")
    if not token:
        raise ValueError("No CSRF token in /getuser response — API may have changed.")
    sess.headers["x-csrf-token"] = token
    sess.headers["Content-Type"]  = "application/json"
    logger.debug(f"Authenticated as: {r.json()['data']['username']}")
    return sess


def _getdir(sess: "_req.Session", path: str) -> list[dict]:
    """
    List the contents of a directory via POST /?r=/getdir.

    Returns a list of file/dir entries:
        [{"type": "dir"|"file"|"back", "path": "...", "name": "..."}, ...]
    'back' entries (..) are automatically filtered out.
    """
    r = sess.post(PLANNING_LISTS_URL + "?r=/getdir", json={"dir": path}, timeout=20)
    r.raise_for_status()
    return [f for f in r.json()["data"]["files"] if f["type"] != "back"]


def _make_dl_url(file_path: str) -> str:
    """
    Build the download URL for a file.

    The filegator API uses Base64-encoded paths:
        GET /?r=/download&path=<url_encode(base64(file_path))>
    """
    b64 = base64.b64encode(file_path.encode()).decode()
    return PLANNING_LISTS_URL + "?r=/download&path=" + quote(b64, safe="")


# ── Step 1: Discover PDF links ─────────────────────────────────────────────────

def _discover_pdf_links(lookback_months: int | None = LOOKBACK_MONTHS) -> list[dict]:
    """
    Enumerate all planning PDFs on the server.

    lookback_months: only scan months within this many months of today.
                     Pass None (via --all flag) to scan all available years.

    Traversal:
        root → year (20XX) → month ("March 2026") → week → *.pdf

    Returns list of dicts:
        {
            "url":        download URL (authenticated),
            "filename":   "Weekly Lists - Planning Applications Received.pdf",
            "year":       2026,
            "month_num":  3,
            "month_name": "March",
            "week_range": "2-6",          ← normalised from "02.03.2026-06.03.2026"
        }
    """
    today  = datetime.today()
    cutoff = (today - timedelta(days=lookback_months * 31)
              if lookback_months is not None else None)

    try:
        sess = _auth_session()
    except Exception as exc:
        logger.error(f"Failed to authenticate with filegator API: {exc}")
        return []

    links: list[dict] = []

    try:
        # ── Year level ────────────────────────────────────────────────────
        for year_item in _getdir(sess, "/"):
            if year_item["type"] != "dir":
                continue
            yn = year_item["name"]
            if not re.fullmatch(r"20\d{2}", yn):
                continue
            year = int(yn)
            logger.info(f"Year: {year}")

            # ── Month level ───────────────────────────────────────────────
            for month_item in _getdir(sess, year_item["path"]):
                if month_item["type"] != "dir":
                    continue
                mn  = month_item["name"]              # e.g. "March 2026"
                mk  = mn.strip().lower().split()[0]   # "march"
                if mk not in MONTH_NAMES:
                    continue
                month_num     = MONTH_NAMES[mk]
                month_display = mk.capitalize()       # "March"

                if cutoff is not None and datetime(year, month_num, 1) < cutoff:
                    logger.debug(f"  Skip {month_display} {year} (outside lookback)")
                    continue

                logger.info(f"  {month_display} {year}")

                # ── Week level ────────────────────────────────────────────
                for week_item in _getdir(sess, month_item["path"]):
                    if week_item["type"] != "dir":
                        continue
                    week_raw    = week_item["name"]           # "02.03.2026-06.03.2026"
                    week_range  = _normalise_week(week_raw)   # "2-6"
                    logger.info(f"    {week_range}  (server: {week_raw!r})")

                    # ── File level ────────────────────────────────────────
                    for file_item in _getdir(sess, week_item["path"]):
                        if file_item["type"] != "file":
                            continue
                        filename = file_item["name"]
                        if not filename.lower().endswith(".pdf"):
                            continue
                        if not any(s in filename.lower() for s in KNOWN_PDF_SUBSTRINGS):
                            logger.debug(f"      Skip (not planning PDF): {filename}")
                            continue

                        links.append({
                            "url":        _make_dl_url(file_item["path"]),
                            "filename":   filename,
                            "year":       year,
                            "month_num":  month_num,
                            "month_name": month_display,
                            "week_range": week_range,
                        })
                        logger.info(f"      + {filename}")

    except Exception as exc:
        logger.error(f"Discovery error: {exc}")
        import traceback
        logger.error(traceback.format_exc())

    return links


def _normalise_week(server_name: str) -> str:
    """
    Convert server date-based week folder names to folder_walker.py format.

    Examples:
        "02.03.2026-06.03.2026"      → "2-6"
        "02.02.2026 - 06.02.2026"    → "2-6"
        "05.01.2026 to 09.01.2026 "  → "5-9"
        "2-6"                         → "2-6"   (already normalised, no-op)
    """
    s = server_name.strip()
    # Match DD.MM.YYYY <sep> DD.MM.YYYY  (sep = '-', ' - ', ' to ')
    m = re.match(
        r"(\d{2})\.(\d{2})\.(\d{4})\s*(?:-+|to)\s*(\d{2})\.(\d{2})\.(\d{4})",
        s, re.IGNORECASE
    )
    if m:
        d1 = int(m.group(1))
        d2 = int(m.group(4))
        return f"{d1}-{d2}"
    return s   # already in a recognised format ("2-6", "01_12-05_12", etc.)


# ── Step 2: Filter — skip PDFs already on disk ────────────────────────────────

def _filter_new(pdf_links: list[dict]) -> list[dict]:
    """
    Return only PDFs not already present on disk.

    Searches recursively by filename within the year/month folder so that
    files previously saved under a different week-range subfolder name are
    correctly skipped.
    """
    new_links: list[dict] = []
    for link in pdf_links:
        year_month = DUFFY_ROOT / str(link["year"]) / link["month_name"]
        if year_month.exists():
            if any(year_month.rglob(link["filename"])):
                logger.debug(f"Already exists, skipping: {link['filename']}")
                continue
        new_links.append(link)
    return new_links


# ── Step 3: Download PDFs ─────────────────────────────────────────────────────

def _download_pdfs(pdf_links: list[dict]) -> list[Path]:
    """
    Download each PDF using the authenticated filegator API.
    All downloads go via GET /?r=/download&path=<base64(path)>.
    """
    try:
        sess = _auth_session()
    except Exception as exc:
        logger.error(f"Auth for downloads failed: {exc}")
        return []

    saved_paths: list[Path] = []

    for link in pdf_links:
        local_path = _build_local_path(link)
        local_path.parent.mkdir(parents=True, exist_ok=True)

        logger.info(f"Downloading: {link['filename']}")
        logger.info(f"  -> {local_path}")

        try:
            r = sess.get(link["url"], timeout=60)
            r.raise_for_status()
            if r.content[:4] == b"%PDF":
                local_path.write_bytes(r.content)
                saved_paths.append(local_path)
                logger.info(f"  Saved ({len(r.content) / 1024:.1f} KB)")
            else:
                logger.error(f"  Response is not a PDF "
                             f"(first bytes: {r.content[:20]!r})")
        except Exception as exc:
            logger.error(f"  Download failed: {exc}")

    return saved_paths


# ── Helper: build the local file path ─────────────────────────────────────────

def _build_local_path(link: dict) -> Path:
    """
    Map a scraped PDF entry to its local storage path.

    E.g.:  E:\\Duffy\\2026\\March\\2-6\\Weekly Lists - Planning Applications Received.pdf
    """
    return (
        DUFFY_ROOT
        / str(link["year"])
        / link["month_name"]
        / link["week_range"]
        / link["filename"]
    )


# ── CLI ───────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Scrape Galway City Council weekly planning PDFs"
    )
    parser.add_argument(
        "--list", action="store_true",
        help="List available PDFs on the website without downloading"
    )
    parser.add_argument(
        "--force", action="store_true",
        help="Re-download all PDFs even if already on disk"
    )
    parser.add_argument(
        "--all", action="store_true", dest="all_history",
        help="Scan all years (no lookback limit) — use once on first server setup"
    )
    args = parser.parse_args()

    downloaded = run_scraper(list_only=args.list, force=args.force,
                             all_history=args.all_history)

    if downloaded and not args.list:
        print(f"\n{len(downloaded)} new PDF(s) downloaded.")
        print("Next step: run 'python main.py' to process them into the database.")
