"""
main.py — Orchestrator for the Duffy Group planning permissions pipeline.

Usage:
    python main.py              # Process all unprocessed weeks
    python main.py --all        # Reprocess ALL weeks (ignore state)
    python main.py --week-only  # Print discovered weeks only (dry run)
"""

import argparse
import logging
import sys
from datetime import datetime
from pathlib import Path

from config import DUFFY_ROOT, LOG_FILE, OUTPUT_DIR, STATE_FILE
from data_processor import (build_master_dataframe, build_summary_dataframe,
                             compute_summary_stats, identify_highlights)
from database import initialise_db, persist_week_result
from folder_walker import (find_all_week_folders, get_unprocessed_weeks,
                           mark_week_processed)
from pdf_extractor import extract_all_week_pdfs
from report_generator import generate_excel_report, generate_html_report

# Optional: vector embeddings (requires chromadb + sentence-transformers)
try:
    from embedder import run_embedder as _run_embedder
    _EMBEDDER_AVAILABLE = True
except ImportError:
    _EMBEDDER_AVAILABLE = False


def setup_logging() -> None:
    LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    stream_handler = logging.StreamHandler(sys.stdout)
    stream_handler.stream = open(sys.stdout.fileno(), mode="w",
                                 encoding="utf-8", buffering=1,
                                 closefd=False)
    handlers = [
        logging.FileHandler(LOG_FILE, encoding="utf-8"),
        stream_handler,
    ]
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s  %(levelname)-8s  %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
        handlers=handlers,
    )


def main(reprocess_all: bool = False, dry_run: bool = False) -> None:
    setup_logging()
    logger = logging.getLogger(__name__)

    logger.info("=" * 60)
    logger.info("Duffy Group – Planning Permissions Pipeline")
    logger.info(f"Data root : {DUFFY_ROOT}")
    logger.info(f"Started   : {datetime.now().strftime('%d %b %Y %H:%M:%S')}")
    logger.info("=" * 60)

    # ── 0. Initialise database ────────────────────────────────────────────────
    initialise_db()

    # ── 1. Discover week folders ──────────────────────────────────────────────
    all_weeks = find_all_week_folders(DUFFY_ROOT)
    if not all_weeks:
        logger.warning("No week folders found. Check DUFFY_ROOT path.")
        return

    logger.info(f"Total week folders found: {len(all_weeks)}")
    for w in all_weeks:
        logger.info(f"  >> {w['week_label']}  ({w['folder_path']})")

    if dry_run:
        logger.info("Dry-run mode: exiting without processing.")
        return

    # ── 2. Filter to unprocessed ──────────────────────────────────────────────
    if reprocess_all:
        to_process = all_weeks
        logger.info("--all flag set: reprocessing ALL weeks.")
    else:
        to_process = get_unprocessed_weeks(all_weeks, STATE_FILE)

    if not to_process:
        logger.info("No new weeks to process. Run with --all to reprocess everything.")
        return

    logger.info(f"Weeks to process: {len(to_process)}")

    # ── 3. Extract + compute per-week ─────────────────────────────────────────
    all_results: list[dict] = []

    for week in sorted(to_process, key=lambda w: w["date_start"]):
        logger.info(f"\n{'─'*50}")
        logger.info(f"Processing: {week['week_label']}")
        logger.info(f"Folder    : {week['folder_path']}")

        try:
            week_data  = extract_all_week_pdfs(week["folder_path"])
            stats      = compute_summary_stats(week_data)
            highlights = identify_highlights(week_data)

            logger.info(
                f"Results   : Received={stats['received_count']} "
                f"Granted={stats['granted_count']} "
                f"Refused={stats['refused_count']} "
                f"EIS={stats['eis_count']} "
                f"ProtStruct={stats['protected_structure_count']}"
            )

            # Persist to SQLite database
            persist_week_result(week, week_data, stats, highlights)

            all_results.append({
                "week":       week,
                "data":       week_data,
                "stats":      stats,
                "highlights": highlights,
            })

        except Exception as exc:
            logger.error(f"Failed to process {week['week_label']}: {exc}", exc_info=True)
            # Continue with remaining weeks

    if not all_results:
        logger.warning("No results to report (all weeks failed extraction).")
        return

    # ── 4. Generate reports ───────────────────────────────────────────────────
    logger.info(f"\n{'─'*50}")
    logger.info("Generating reports …")

    master_frames = build_master_dataframe(all_results)
    summary_df    = build_summary_dataframe(all_results)

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    excel_path = generate_excel_report(all_results, master_frames, summary_df)
    html_path  = generate_html_report(all_results, summary_df)

    # ── 5. Update vector embedding store (incremental) ───────────────────────
    if _EMBEDDER_AVAILABLE:
        logger.info(f"\n{'─'*50}")
        logger.info("Updating vector store (new rows only)…")
        try:
            embedded = _run_embedder(rebuild=False)
            logger.info(f"Vector store: {embedded} new row(s) embedded.")
        except Exception as exc:
            logger.warning(f"Embedder failed (non-fatal): {exc}")
    else:
        logger.info("Embedder not available (chromadb/sentence-transformers not installed).")

    # ── 6. Mark weeks as processed ────────────────────────────────────────────
    if not reprocess_all:
        for result in all_results:
            mark_week_processed(result["week"], STATE_FILE)

    # ── 7. Final summary ──────────────────────────────────────────────────────
    total_received  = sum(r["stats"]["received_count"]  for r in all_results)
    total_granted   = sum(r["stats"]["granted_count"]   for r in all_results)
    total_refused   = sum(r["stats"]["refused_count"]   for r in all_results)
    total_highlights = sum(len(r["highlights"])          for r in all_results)

    logger.info("\n" + "=" * 60)
    logger.info("PIPELINE COMPLETE")
    logger.info(f"  Weeks processed : {len(all_results)}")
    logger.info(f"  Total Received  : {total_received}")
    logger.info(f"  Total Granted   : {total_granted}")
    logger.info(f"  Total Refused   : {total_refused}")
    logger.info(f"  Highlights      : {total_highlights}")
    logger.info(f"  Excel report    : {excel_path}")
    logger.info(f"  HTML report     : {html_path}")
    logger.info("=" * 60)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Duffy Group – Galway City Council Planning Data Pipeline"
    )
    parser.add_argument(
        "--all", action="store_true",
        help="Reprocess ALL weeks (ignore processed state)"
    )
    parser.add_argument(
        "--week-only", action="store_true",
        help="Dry run: discover and list week folders only, do not process"
    )
    args = parser.parse_args()
    main(reprocess_all=args.all, dry_run=args.week_only)
