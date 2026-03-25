"""
rag_engine.py — Intent classifier, query router, and context assembler.

This is the brain of the RAG system. It:
  1. Classifies the user's question into one of 5 intent types
  2. Routes to the right data source (SQLite or ChromaDB)
  3. Assembles a clean context string for the LLM
  4. Returns both the LLM answer and the source records

Intent types:
  STRUCTURED  — "applications in Salthill", "refused in December", "file 26/3"
  AGGREGATE   — "how many", "most active", "approval rate", "trend"
  SEMANTIC    — "large housing near the sea", "development involving crèche"
  OVERVIEW    — "summary", "what happened this week", "overview"
  HYBRID      — combines structured filter + semantic re-ranking

Usage:
    from rag_engine import answer_question
    result = answer_question("Which areas had the most applications in 2026?")
    print(result["answer"])
    print(result["sources"])
"""

import logging
import re
from typing import Optional

from query_engine import (
    get_database_stats,
    get_applications_by_area,
    get_applications_by_applicant,
    get_approval_rate_by_area,
    get_highlights,
    get_monthly_summary,
    search_applications,
)

# Optional semantic search (requires embedder to have been run)
try:
    from embedder import semantic_search
    _SEMANTIC_AVAILABLE = True
except ImportError:
    _SEMANTIC_AVAILABLE = False

logger = logging.getLogger(__name__)


# ── Galway area names (for STRUCTURED intent detection) ─────────────────────

KNOWN_AREAS = [
    "salthill", "knocknacarra", "mervue", "bohermore", "shantalla",
    "westside", "rahoon", "renmore", "ballybane", "doughiska",
    "ballymoneen", "castlegar", "tuam road", "headford road",
    "newcastle", "bushypark", "terryland", "wellpark", "merlin park",
    "ballybrit", "briarhill", "parkmore", "coolough", "barna",
    "woodquay", "eyre square", "shop street", "dominick street",
    "galway city centre", "city centre",
]

MONTH_NAMES = {
    "january": 1, "february": 2, "march": 3, "april": 4,
    "may": 5, "june": 6, "july": 7, "august": 8,
    "september": 9, "october": 10, "november": 11, "december": 12,
}


# ── Intent classification ────────────────────────────────────────────────────

def classify_intent(question: str) -> str:
    """
    Classify the question into one of: OVERVIEW, AGGREGATE, STRUCTURED,
    SEMANTIC, HYBRID.

    Uses keyword matching — no LLM call needed for this step.
    """
    q = question.lower()

    # OVERVIEW: general summary requests
    if any(w in q for w in [
        "overview", "summary", "what happened", "this week", "last week",
        "previous week", "latest", "update", "briefing", "report",
        "tell me about", "what's new", "show me everything", "all applications",
    ]):
        return "OVERVIEW"

    # AGGREGATE: counting and ranking questions
    if any(w in q for w in [
        "how many", "most active", "most applications", "most planning",
        "top ", "least", "count", "most common", "most popular",
        "approval rate", "trend", "per month", "by area", "by month",
        "ranking", "statistics", "stats", "breakdown", "compare",
        "highest", "lowest", "total", "average", "percentage",
        "which area", "which areas", "which applicant",
    ]):
        return "AGGREGATE"

    # STRUCTURED: direct lookups by known filters
    has_area = any(area in q for area in KNOWN_AREAS)
    has_month = any(m in q for m in MONTH_NAMES)
    has_year = bool(re.search(r"\b(2025|2026|2027)\b", q))
    has_file = bool(re.search(r"\b\d{2}/\d+\b", q))   # e.g. "26/3"
    has_status = any(w in q for w in [
        "received", "granted", "refused", "invalid", "retention",
        "eis", "protected structure", "accepted", "approved",
    ])
    has_applicant_clue = any(w in q for w in [
        "applicant", "developer", "applied by", "submitted by",
        "o'malley", "omalley", "construction", "galway city council",
    ])

    if has_file or (has_area and not _is_vague(q)) or has_applicant_clue:
        return "STRUCTURED"

    if has_status and not any(w in q for w in ["large", "similar", "near", "involving"]):
        return "STRUCTURED"

    if (has_month or has_year) and has_status:
        return "STRUCTURED"

    # SEMANTIC: conceptual / descriptive queries
    if any(w in q for w in [
        "similar to", "near", "like", "involving", "related to",
        "development", "housing", "residential", "commercial", "hotel",
        "crèche", "creche", "apartment", "retail", "office",
        "large", "small", "significant", "major", "minor",
        "planning permission", "what kind", "describe",
    ]):
        # If also has structured clues, it's hybrid
        if has_area or has_month or has_year or has_status:
            return "HYBRID"
        return "SEMANTIC"

    # Default to HYBRID for anything ambiguous
    if has_area or has_month or has_year:
        return "HYBRID"

    return "SEMANTIC"


def _is_vague(q: str) -> bool:
    """Return True if the area mention is probably vague ('galway city')."""
    vague = ["galway city", "in galway", "galway area", "co. galway"]
    return any(v in q for v in vague)


# ── Query routing ────────────────────────────────────────────────────────────

def route_query(question: str, intent: str,
                max_results: int = 20) -> list[dict]:
    """
    Route the question to the appropriate data source(s) and return records.
    All records are returned as dicts (same schema as query_engine outputs).
    """
    q = question.lower()

    # ── OVERVIEW ────────────────────────────────────────────────────────────
    if intent == "OVERVIEW":
        stats = get_database_stats()
        weeks = get_monthly_summary()
        # "last week" / "this week" → only the single most recent week
        # "overview" / "summary" → last 3 weeks
        single_week_triggers = ["last week", "previous week", "this week"]
        if any(kw in q for kw in single_week_triggers):
            recent_weeks = weeks[-1:] if weeks else []
        else:
            recent_weeks = weeks[-3:] if len(weeks) >= 3 else weeks
        return [{"_type": "stats", **stats}] + \
               [{"_type": "week", **w} for w in recent_weeks]

    # ── AGGREGATE ────────────────────────────────────────────────────────────
    if intent == "AGGREGATE":
        year = _extract_year(q)
        month = _extract_month(q)

        if any(w in q for w in ["approval rate", "refused", "granted vs", "success rate"]):
            return get_approval_rate_by_area(year=year)

        if any(w in q for w in ["applicant", "developer", "builder", "company", "who submitted"]):
            return get_applications_by_applicant(year=year, top_n=max_results)

        if any(w in q for w in ["trend", "per month", "by month", "weekly", "over time"]):
            return get_monthly_summary()

        # Default aggregate: by area
        source_type = _extract_source_type(q)
        return get_applications_by_area(
            year=year, month=month,
            source_type=source_type or "received",
            top_n=max_results,
        )

    # ── STRUCTURED ───────────────────────────────────────────────────────────
    if intent == "STRUCTURED":
        area       = _extract_area(q)
        year       = _extract_year(q)
        month      = _extract_month(q)
        source     = _extract_source_type(q)
        applicant  = _extract_applicant(q)
        file_num   = _extract_file_number(question)  # keep original case
        eis_only   = "eis" in q
        prot_only  = "protected structure" in q
        flag_str   = _extract_flag(q)

        if flag_str:
            return get_highlights(flag_type=flag_str, area=area, year=year,
                                  limit=max_results)

        return search_applications(
            applicant=applicant,
            area=area,
            source_type=source,
            year=year,
            month=month,
            eis_only=eis_only,
            protected_structure_only=prot_only,
            flags=flag_str or None,
            limit=max_results,
        )

    # ── SEMANTIC ─────────────────────────────────────────────────────────────
    if intent == "SEMANTIC":
        if not _SEMANTIC_AVAILABLE:
            logger.warning("Semantic search unavailable — falling back to keyword search.")
            return search_applications(keyword=question, limit=max_results)

        chroma_filters = _build_chroma_filters(q)
        results = semantic_search(question, n_results=max_results,
                                  filters=chroma_filters or None)
        # Enrich with SQLite db_id → full record if needed
        return results

    # ── HYBRID ────────────────────────────────────────────────────────────────
    if intent == "HYBRID":
        area   = _extract_area(q)
        year   = _extract_year(q)
        month  = _extract_month(q)
        source = _extract_source_type(q)

        # First: structured filter from SQLite
        structured = search_applications(
            area=area, year=year, month=month,
            source_type=source, limit=50,
        )

        if not structured:
            # Fallback to pure semantic if no structured hits
            if _SEMANTIC_AVAILABLE:
                return semantic_search(question, n_results=max_results)
            return []

        # If semantic is available, re-rank by similarity
        if _SEMANTIC_AVAILABLE:
            chroma_filters = {}
            if area:
                chroma_filters["area"] = area
            if year:
                chroma_filters["year"] = {"$eq": year}
            if source:
                chroma_filters["source_type"] = source

            semantic = semantic_search(
                question, n_results=max_results,
                filters=chroma_filters or None,
            )
            # Merge: prefer semantic ranking, fill with structured remainder
            seen_files = {r.get("file_number") for r in semantic}
            extra = [r for r in structured if r.get("file_number") not in seen_files]
            return semantic + extra[:max(0, max_results - len(semantic))]

        return structured[:max_results]

    return []


# ── Context assembly ─────────────────────────────────────────────────────────

def assemble_context(records: list[dict], intent: str,
                     max_records: int = 20) -> str:
    """
    Format retrieved records into a context string for the LLM.

    Keeps descriptions to 300 chars each.
    Total context stays within ~6,000 tokens.
    """
    if not records:
        return "No matching planning applications found in the database."

    lines = []

    # ── OVERVIEW: stats block ────────────────────────────────────────────────
    stats_records = [r for r in records if r.get("_type") == "stats"]
    week_records  = [r for r in records if r.get("_type") == "week"]
    app_records   = [r for r in records
                     if r.get("_type") not in ("stats", "week")]

    if stats_records:
        s = stats_records[0]
        lines.append("=== DATABASE OVERVIEW ===")
        lines.append(f"Total applications : {s.get('total_applications', '?')}")
        lines.append(f"Received           : {s.get('received', '?')}")
        lines.append(f"Granted            : {s.get('granted', '?')}")
        lines.append(f"Refused            : {s.get('refused', '?')}")
        lines.append(f"EIS required       : {s.get('eis_required', '?')}")
        lines.append(f"Protected structs  : {s.get('protected_structures', '?')}")
        lines.append(f"Data range         : {s.get('data_from', '?')} to {s.get('data_to', '?')}")
        top = s.get("top_areas_by_activity", [])
        if top:
            lines.append("Top areas          : " +
                         ", ".join(f"{a['area']} ({a['n']})" for a in top))
        lines.append("")

    if week_records:
        lines.append("=== RECENT WEEKS ===")
        for w in week_records:
            lines.append(
                f"  {w.get('week_label','?'):35s} "
                f"Received={w.get('received_count',0):3d}  "
                f"Granted={w.get('granted_count',0):3d}  "
                f"Refused={w.get('refused_count',0):2d}  "
                f"Approval={w.get('approval_rate','?')}%"
            )
        lines.append("")

    # ── AGGREGATE: summary rows ──────────────────────────────────────────────
    if intent == "AGGREGATE" and app_records:
        lines.append("=== QUERY RESULTS ===")
        for r in app_records[:max_records]:
            # Area-grouped results
            if "total" in r and "area" in r:
                lines.append(
                    f"  {r['area']:30s}  total={r['total']:3d}"
                    f"  eis={r.get('eis_count',0)}  prot={r.get('prot_count',0)}"
                )
            # Applicant-grouped
            elif "total_applications" in r:
                lines.append(
                    f"  {r.get('applicant','?'):35s}  "
                    f"total={r['total_applications']:3d}  "
                    f"types={r.get('types','?')}"
                )
            # Approval rate
            elif "approval_rate_pct" in r:
                lines.append(
                    f"  {r.get('area','?'):30s}  "
                    f"recv={r.get('received',0):3d}  "
                    f"granted={r.get('granted',0):3d}  "
                    f"refused={r.get('refused',0):2d}  "
                    f"rate={r.get('approval_rate_pct','?')}%"
                )
            # Weekly trend
            elif "received_count" in r:
                lines.append(
                    f"  {r.get('week_label','?'):35s}  "
                    f"recv={r.get('received_count',0):3d}  "
                    f"granted={r.get('granted_count',0):3d}  "
                    f"rate={r.get('approval_rate','?')}%"
                )
        lines.append("")

    # ── APPLICATION RECORDS ──────────────────────────────────────────────────
    if app_records and intent not in ("AGGREGATE",):
        lines.append("=== MATCHING APPLICATIONS ===")
        for r in app_records[:max_records]:
            desc = (r.get("description") or "")[:300]
            score = r.get("similarity_score")
            score_str = f"  [similarity={score:.2f}]" if score is not None else ""
            lines.append(
                f"\nWeek     : {r.get('week_label', r.get('week_label', '?'))}\n"
                f"File     : {r.get('file_number', '?')}{score_str}\n"
                f"Applicant: {r.get('applicant', '?')}\n"
                f"Area     : {r.get('area', '?')}\n"
                f"Type     : {r.get('app_type', '?')}  |  "
                f"Status   : {r.get('source_type', r.get('source', '?'))}\n"
                f"Flags    : {r.get('flags', 'None')}\n"
                f"Desc     : {desc}"
            )
        lines.append("")

    return "\n".join(lines)


# ── Public API ───────────────────────────────────────────────────────────────

def retrieve_context(question: str,
                     max_results: int = 20) -> dict:
    """
    Classify + route + assemble.
    Returns:
      {
        "intent":   "AGGREGATE",
        "records":  [...],          # raw dicts from query_engine / ChromaDB
        "context":  "=== ...",      # formatted string for LLM prompt
      }
    """
    intent  = classify_intent(question)
    logger.info(f"Intent classified as: {intent}")

    records = route_query(question, intent, max_results=max_results)
    logger.info(f"Records retrieved: {len(records)}")

    context = assemble_context(records, intent, max_records=max_results)

    return {
        "intent":  intent,
        "records": records,
        "context": context,
    }


# ── Field extraction helpers ─────────────────────────────────────────────────

def _extract_year(q: str) -> Optional[int]:
    m = re.search(r"\b(2025|2026|2027)\b", q)
    return int(m.group(1)) if m else None


def _extract_month(q: str) -> Optional[int]:
    for name, num in MONTH_NAMES.items():
        if name in q:
            return num
    return None


def _extract_area(q: str) -> Optional[str]:
    for area in KNOWN_AREAS:
        if area in q:
            return area.title()
    return None


def _extract_source_type(q: str) -> Optional[str]:
    if any(w in q for w in ["granted", "accepted", "approved"]):
        return "granted"
    if "refused" in q:
        return "refused"
    if "received" in q:
        return "received"
    if "invalid" in q:
        return "invalid"
    return None


def _extract_applicant(q: str) -> Optional[str]:
    # Look for known name patterns: "O'Malley", "by <Name>"
    m = re.search(r"(?:by|from|applicant)\s+([A-Z][a-z]+(?:\s+[A-Z][a-z]+)*)", q,
                  re.IGNORECASE)
    if m:
        return m.group(1)
    # Capitalised words after "for" — e.g. "O Malley Construction"
    m = re.search(r"for\s+([A-Z][a-zA-Z''\s]{3,30}(?:Construction|Ltd|Group|Council|Dev))",
                  q, re.IGNORECASE)
    if m:
        return m.group(1).strip()
    return None


def _extract_file_number(q: str) -> Optional[str]:
    m = re.search(r"\b(\d{2}/\d+)\b", q)
    return m.group(1) if m else None


def _extract_flag(q: str) -> Optional[str]:
    if "large development" in q or "large dev" in q:
        return "Large Development"
    if "protected structure" in q:
        return "Protected Structure"
    if "eis" in q:
        return "EIS Required"
    return None


def _build_chroma_filters(q: str) -> dict:
    """Build ChromaDB metadata filters from question text."""
    filters = {}
    area = _extract_area(q)
    if area:
        filters["area"] = area
    year = _extract_year(q)
    if year:
        filters["year"] = {"$eq": year}
    source = _extract_source_type(q)
    if source:
        filters["source_type"] = source
    return filters
