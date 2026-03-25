#!/bin/bash
# run_pipeline.sh — Weekly pipeline runner for Linux/Hetzner
# Cron usage: 0 8 * * 1 cd /home/duffy/solution && bash run_pipeline.sh >> logs/cron.log 2>&1

set -e
cd "$(dirname "$0")"

# Load .env if present (for DATA_DIR, LLM_PROVIDER, API keys)
if [ -f .env ]; then
    export $(grep -v '^#' .env | xargs)
fi

mkdir -p logs

echo "=== $(date '+%Y-%m-%d %H:%M:%S') — Pipeline start ==="

echo "Step 1: Scraping new PDFs..."
python scraper.py

echo "Step 2: Processing PDFs into database..."
python main.py

echo "=== $(date '+%Y-%m-%d %H:%M:%S') — Pipeline complete ==="
echo "Start chat: streamlit run chat_app.py"
