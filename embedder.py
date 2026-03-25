"""
embedder.py — Build and maintain a vector embedding store for all planning applications.

This is the data ingestion brain of the RAG system. It:
  1. Reads application records from the SQLite database (database.py)
  2. Converts each record into a rich text string for embedding
  3. Generates vector embeddings using sentence-transformers (local, free)
  4. Stores embeddings + metadata in ChromaDB (local vector store)
  5. Tracks which rows are already embedded (incremental updates only)

WHY vectors?
  SQLite FTS5 (already built) finds exact keyword matches.
  Vectors find SEMANTIC matches — "large housing development" will match
  "238 residential units" even without the word "housing".
  Together they power the hybrid RAG search in rag_engine.py (Phase 3).

Usage:
    python embedder.py                  # Embed only new rows (incremental)
    python embedder.py --rebuild        # Delete and re-embed everything
    python embedder.py --stats          # Show collection stats only
"""

import argparse
import logging
import sys
from pathlib import Path
from typing import Optional

# ── Dependency checks with clear error messages ───────────────────────────────
try:
    import chromadb
    from chromadb.config import Settings
except ImportError:
    print("ERROR: chromadb not installed.  Run: pip install chromadb")
    sys.exit(1)

try:
    from sentence_transformers import SentenceTransformer
except ImportError:
    print("ERROR: sentence-transformers not installed.")
    print("Run: pip install sentence-transformers")
    sys.exit(1)

from sklearn.feature_extraction.text import TfidfVectorizer
import numpy as np

from config import BASE_DIR
from database import get_connection

# ── Config ────────────────────────────────────────────────────────────────────

# Where ChromaDB stores its files (persisted across runs)
CHROMA_DIR = BASE_DIR / "chroma_db"

# Collection name inside ChromaDB
COLLECTION_NAME = "planning_applications"

# Embedding model — runs 100% locally, no API key, ~90 MB download on first run
# all-MiniLM-L6-v2: 384-dimensional, fast, good for short English texts
EMBEDDING_MODEL = "all-MiniLM-L6-v2"

# How many rows to embed in one batch (avoids RAM spikes)
BATCH_SIZE = 64

# ── Logging ───────────────────────────────────────────────────────────────────

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s  %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
    stream=sys.stdout,
)
logger = logging.getLogger(__name__)


# ── Public API ─────────────────────────────────────────────────────────────────

def run_embedder(rebuild: bool = False) -> int:
    """
    Main entry point. Embeds all new rows (or rebuilds from scratch).
    Returns the number of rows embedded.
    """
    logger.info("=" * 60)
    logger.info("Planning Applications Embedder")
    logger.info(f"Model     : {EMBEDDING_MODEL}")
    logger.info(f"Store     : {CHROMA_DIR}")
    logger.info("=" * 60)

    # Step 1 — Load the embedding model (downloads ~90 MB on first run)
    logger.info("Loading embedding model (first run downloads ~90 MB)...")
    model = SentenceTransformer(EMBEDDING_MODEL)
    logger.info("Model loaded.")

    # Step 2 — Connect to ChromaDB
    client     = _get_chroma_client()
    collection = _get_or_create_collection(client, rebuild)

    # Step 3 — Load rows from SQLite
    rows = _load_rows_from_db()
    logger.info(f"Rows in SQLite applications table: {len(rows)}")

    if not rows:
        logger.warning("No application rows found in database. Run main.py first.")
        return 0

    # Step 4 — Filter to only rows not yet embedded (unless rebuild)
    if rebuild:
        rows_to_embed = rows
        logger.info("Rebuild mode: embedding all rows.")
    else:
        already_embedded = _get_already_embedded_ids(collection)
        rows_to_embed = [r for r in rows if str(r["id"]) not in already_embedded]
        logger.info(f"Already embedded: {len(already_embedded)}")
        logger.info(f"New rows to embed: {len(rows_to_embed)}")

    if not rows_to_embed:
        logger.info("Nothing to embed. Vector store is up to date.")
        _print_stats(collection)
        return 0

    # Step 5 — Build embedding texts
    texts, ids, metadatas = _prepare_embedding_data(rows_to_embed)

    # Step 6 — Generate embeddings in batches
    logger.info(f"Generating embeddings ({len(texts)} texts, batch size {BATCH_SIZE})...")
    all_embeddings = []
    for i in range(0, len(texts), BATCH_SIZE):
        batch = texts[i: i + BATCH_SIZE]
        batch_embeddings = model.encode(batch, show_progress_bar=False)
        all_embeddings.extend(batch_embeddings.tolist())
        logger.info(f"  Embedded {min(i + BATCH_SIZE, len(texts))}/{len(texts)}")

    # Step 7 — Store in ChromaDB
    logger.info("Storing embeddings in ChromaDB...")
    collection.upsert(
        ids=ids,
        embeddings=all_embeddings,
        documents=texts,
        metadatas=metadatas,
    )

    logger.info(f"Done. {len(rows_to_embed)} row(s) embedded.")
    _print_stats(collection)
    return len(rows_to_embed)


def get_collection():
    """Return the ChromaDB collection (used by rag_engine.py in Phase 3)."""
    client = _get_chroma_client()
    # Note: do NOT pass embedding_function here — ChromaDB 1.5.5 rejects it
    # when the collection was created without one. We embed queries manually.
    return client.get_collection(name=COLLECTION_NAME)


def semantic_search(query: str, n_results: int = 10,
                    filters: Optional[dict] = None) -> list[dict]:
    """
    Search the vector store for applications semantically similar to `query`.

    `filters` is a ChromaDB where clause, e.g.:
        {"source_type": "received"}
        {"year": {"$eq": 2026}}
        {"area": {"$in": ["Salthill", "Knocknacarra"]}}

    Returns list of application dicts with a "similarity_score" key added.
    """
    collection = get_collection()

    # Embed the query manually (avoids ChromaDB 1.5.5 embedding_function conflict)
    model        = SentenceTransformer(EMBEDDING_MODEL)
    query_vector = model.encode([query]).tolist()

    query_params = {
        "query_embeddings": query_vector,
        "n_results":        min(n_results, collection.count()),
        "include":          ["documents", "metadatas", "distances"],
    }
    if filters:
        query_params["where"] = filters

    results = collection.query(**query_params)

    # Combine documents, metadatas, and distances into clean dicts
    output = []
    for doc, meta, dist in zip(
        results["documents"][0],
        results["metadatas"][0],
        results["distances"][0],
    ):
        row = dict(meta)
        row["embedding_text"]   = doc
        row["similarity_score"] = round(1.0 - dist, 4)  # 1=identical, 0=unrelated
        output.append(row)

    return output


def get_tfidf_keywords(text: str, top_n: int = 10) -> list[str]:
    """
    Use scikit-learn TF-IDF to extract the most important keywords from
    a collection of planning descriptions.

    This is useful for:
    - Understanding what the data is about at a glance
    - Building query expansion (adding synonyms/related terms)
    - Powering the "trending topics" feature in the chat UI

    Returns top N keywords by TF-IDF score.
    """
    rows = _load_rows_from_db()
    if not rows:
        return []

    descriptions = [r.get("description", "") for r in rows if r.get("description")]

    vectorizer = TfidfVectorizer(
        max_features=500,
        stop_words="english",
        ngram_range=(1, 2),      # single words + 2-word phrases
        min_df=2,                # must appear in at least 2 documents
    )
    tfidf_matrix = vectorizer.fit_transform(descriptions)

    # Transform the query text to find relevant terms
    query_vec = vectorizer.transform([text])
    scores    = (tfidf_matrix.T @ query_vec.T).toarray().flatten()
    top_idx   = scores.argsort()[-top_n:][::-1]

    feature_names = vectorizer.get_feature_names_out()
    return [feature_names[i] for i in top_idx if scores[i] > 0]


def print_collection_stats():
    """Print current ChromaDB collection statistics."""
    try:
        client     = _get_chroma_client()
        collection = client.get_collection(COLLECTION_NAME)
        _print_stats(collection)
    except Exception:
        logger.info("ChromaDB collection does not exist yet. Run embedder.py first.")


# ── Internal helpers ───────────────────────────────────────────────────────────

def _get_chroma_client():
    """Create a persistent ChromaDB client."""
    CHROMA_DIR.mkdir(parents=True, exist_ok=True)
    return chromadb.PersistentClient(path=str(CHROMA_DIR))


def _get_embedding_function():
    """Return a ChromaDB-compatible embedding function wrapping sentence-transformers."""
    from chromadb.utils.embedding_functions import SentenceTransformerEmbeddingFunction
    return SentenceTransformerEmbeddingFunction(model_name=EMBEDDING_MODEL)


def _get_or_create_collection(client, rebuild: bool):
    """Get or create the ChromaDB collection. Delete first if rebuild=True."""
    if rebuild:
        try:
            client.delete_collection(COLLECTION_NAME)
            logger.info("Deleted existing collection for rebuild.")
        except Exception:
            pass  # Collection didn't exist yet

    try:
        collection = client.get_collection(COLLECTION_NAME)
        logger.info(f"Using existing collection '{COLLECTION_NAME}' "
                    f"({collection.count()} vectors)")
    except Exception:
        collection = client.create_collection(
            name=COLLECTION_NAME,
            metadata={"hnsw:space": "cosine"},  # cosine similarity for text
        )
        logger.info(f"Created new collection '{COLLECTION_NAME}'")

    return collection


def _load_rows_from_db() -> list[dict]:
    """Load all application rows from SQLite, including week metadata."""
    sql = """
        SELECT
            a.id,
            a.week_label,
            a.source_type,
            a.file_number,
            a.applicant,
            a.app_type,
            a.date_received,
            a.description,
            a.eis,
            a.protected_structure,
            a.area,
            a.address,
            a.eircode,
            a.year,
            a.month,
            a.flags,
            a.mo_date,
            a.mo_number
        FROM applications a
        ORDER BY a.year DESC, a.month DESC
    """
    with get_connection() as conn:
        rows = conn.execute(sql).fetchall()
    return [dict(r) for r in rows]


def _get_already_embedded_ids(collection) -> set[str]:
    """Return the set of SQLite row IDs already in ChromaDB."""
    if collection.count() == 0:
        return set()
    # Get all IDs stored in ChromaDB
    result = collection.get(include=[])
    return set(result["ids"])


def _prepare_embedding_data(rows: list[dict]) -> tuple[list, list, list]:
    """
    Convert SQLite rows into:
      texts     — rich text string to embed (what the model reads)
      ids       — unique string ID per row (maps back to SQLite)
      metadatas — structured fields stored alongside the vector

    The embedding text is designed to give the model maximum signal:
      "Applicant: O'Malley Construction | Type: EIS Permission (E) |
       Status: received | Area: Ballymoneen | Week: 02 Feb 2026 to 06 Feb 2026 |
       Flags: Large Development |
       Description: 238 residential units comprising 90 four-bed houses..."
    """
    texts     = []
    ids       = []
    metadatas = []

    # Human-readable app type labels
    app_type_labels = {"P": "Planning Permission", "R": "Retention", "E": "EIS Application"}

    for row in rows:
        # ── Build the embedding text ────────────────────────────────────────
        app_type_label = app_type_labels.get(row.get("app_type", ""), row.get("app_type", ""))
        flags_str      = row.get("flags", "") or "None"
        description    = (row.get("description", "") or "")[:500]   # cap at 500 chars

        text = (
            f"Applicant: {row.get('applicant', 'Unknown')} | "
            f"Type: {app_type_label} | "
            f"Status: {row.get('source_type', '')} | "
            f"Area: {row.get('area', '')} | "
            f"Address: {row.get('address', '')} | "
            f"Week: {row.get('week_label', '')} | "
            f"Date: {row.get('date_received', '')} | "
            f"File: {row.get('file_number', '')} | "
            f"Flags: {flags_str} | "
            f"Description: {description}"
        )

        # ── Metadata stored in ChromaDB (filterable, not embedded) ──────────
        metadata = {
            "db_id":       str(row["id"]),          # link back to SQLite
            "file_number": row.get("file_number", "") or "",
            "applicant":   row.get("applicant", "")  or "",
            "app_type":    row.get("app_type", "")   or "",
            "source_type": row.get("source_type", "") or "",
            "area":        row.get("area", "")        or "",
            "week_label":  row.get("week_label", "")  or "",
            "year":        int(row.get("year", 0)  or 0),
            "month":       int(row.get("month", 0) or 0),
            "flags":       flags_str,
            "eis":         row.get("eis", "N")       or "N",
            "prot_struct": row.get("protected_structure", "N") or "N",
        }

        texts.append(text)
        ids.append(str(row["id"]))       # ChromaDB IDs must be strings
        metadatas.append(metadata)

    return texts, ids, metadatas


def _print_stats(collection) -> None:
    """Print a summary of what's in the ChromaDB collection."""
    count = collection.count()
    logger.info("-" * 40)
    logger.info(f"ChromaDB collection : {COLLECTION_NAME}")
    logger.info(f"Total vectors       : {count}")
    logger.info(f"Stored at           : {CHROMA_DIR}")
    logger.info("-" * 40)


# ── CLI ───────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Embed planning applications into ChromaDB vector store"
    )
    parser.add_argument(
        "--rebuild", action="store_true",
        help="Delete existing vectors and re-embed everything from scratch"
    )
    parser.add_argument(
        "--stats", action="store_true",
        help="Show collection statistics only (no embedding)"
    )
    args = parser.parse_args()

    if args.stats:
        print_collection_stats()
    else:
        run_embedder(rebuild=args.rebuild)
