@echo off
setlocal EnableDelayedExpansion
cd /d "%~dp0"

echo ============================================================
echo  Duffy Group - Planning Permissions Data Ingestion Pipeline
echo ============================================================
echo.

REM ── Step 1: Check Python is available ──────────────────────────────────────
python --version >nul 2>&1
if errorlevel 1 (
    echo ERROR: Python not found. Install Python 3.10+ and add to PATH.
    pause & exit /b 1
)

REM ── Step 2: Install / verify dependencies ──────────────────────────────────
echo [1/5] Installing Python dependencies...
pip install pdfplumber playwright chromadb sentence-transformers scikit-learn openai streamlit --quiet
if errorlevel 1 (
    echo ERROR: pip install failed. Check internet connection.
    pause & exit /b 1
)
echo       Done.
echo.

REM ── Step 3: Install Playwright browser (first time only) ───────────────────
echo [2/5] Installing Playwright Chromium browser (first run only, ~120 MB)...
python -m playwright install chromium
if errorlevel 1 (
    echo WARNING: Playwright browser install failed.
    echo          Scraper will not work until this is resolved.
    echo          Try: python -m playwright install chromium
)
echo       Done.
echo.

REM ── Step 4: Run web scraper (download new weekly PDFs) ─────────────────────
echo [3/5] Running web scraper (downloads new PDFs from galwaycity.ie)...
echo       This requires internet access and ~30 seconds.
python scraper.py
if errorlevel 1 (
    echo WARNING: Scraper encountered errors. Check output above.
    echo          Continuing with existing local PDFs...
)
echo.

REM ── Step 5: Run main pipeline (extract PDFs -> SQLite + reports) ───────────
echo [4/5] Running main pipeline (PDF extraction, database, reports)...
python main.py
if errorlevel 1 (
    echo ERROR: Main pipeline failed. Check logs in output\pipeline.log
    pause & exit /b 1
)
echo.

REM ── Step 6: Run embedder (embed any rows not yet in ChromaDB) ──────────────
echo [5/5] Running embedder (vector store update, incremental)...
echo       First run downloads ~90 MB embedding model.
python embedder.py
if errorlevel 1 (
    echo WARNING: Embedder failed. Semantic search will be unavailable.
    echo          Try: python embedder.py --rebuild
)
echo.

echo ============================================================
echo  PIPELINE COMPLETE
echo ============================================================
echo.
echo  Outputs:
echo    Database : state\planning.db
echo    Excel    : output\planning_report_*.xlsx
echo    HTML     : output\planning_digest_*.html
echo    Vectors  : chroma_db\
echo.
echo  Next steps:
echo    View Excel report : start output\planning_report_*.xlsx
echo    Open HTML report  : start output\planning_digest_*.html
echo    Check DB stats    : python embedder.py --stats
echo    Test queries      : python verify_queries.py
echo.
pause
