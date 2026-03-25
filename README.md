# Duffy Group — Galway City Council Planning Intelligence

An automated pipeline that scrapes Galway City Council's weekly planning lists,
processes them into a searchable database, and exposes a natural-language chat
interface powered by an LLM.

---

## What it does

1. **Scrapes** PDF planning lists from `files.galwaycity.ie` every week
2. **Parses** planning applications (received, granted, refused, etc.) from the PDFs
3. **Stores** structured data in SQLite + ChromaDB vector embeddings
4. **Answers** natural-language questions via a Streamlit chat app

---

## Quick start (local)

```bash
# 1. Clone
git clone https://github.com/<username>/duffy-planning.git
cd duffy-planning

# 2. Install dependencies
pip install -r requirements.txt

# 3. Configure
cp .env.example .env
# Edit .env: set LLM_PROVIDER and the matching API key

# 4. Download PDFs (last 3 months by default)
python scraper.py

# 5. Process into database
python main.py

# 6. Start the chat app
streamlit run chat_app.py
```

---

## LLM providers

| Provider | Env var | Cost | Notes |
|----------|---------|------|-------|
| **Groq** (recommended) | `GROQ_API_KEY` | Free (6,000 req/month) | Llama 3.3 70B, <1s response |
| OpenAI | `OPENAI_API_KEY` | ~€0.50/month | GPT-4o-mini |
| Gemini | `GOOGLE_API_KEY` | ~€0.10/month | Gemini 2.0 Flash |
| Claude | `ANTHROPIC_API_KEY` | ~€2/month | Claude Sonnet |
| Ollama | `OLLAMA_HOST` | Free (local only) | Llama 3.2, requires local server |

Set `LLM_PROVIDER=groq` (or whichever you chose) in `.env`.

---

## Cloud setup (Hetzner)

### First-time deploy

```bash
# On the server
git clone https://github.com/<username>/duffy-planning.git /home/duffy/solution
cd /home/duffy/solution
pip install -r requirements.txt

# Configure paths and LLM
cp .env.example .env
nano .env
# Set: LLM_PROVIDER=groq, GROQ_API_KEY=<your key>, DATA_DIR=/home/duffy/data
```

**Option A — Transfer existing data (recommended, instant):**
```bash
# From your local Windows machine (Git Bash or WSL)
scp -r "E:/Duffy/solution/planning.db"  user@server:/home/duffy/solution/
scp -r "E:/Duffy/solution/chroma_db/"   user@server:/home/duffy/solution/
scp -r "E:/Duffy/2025/"                 user@server:/home/duffy/data/
scp -r "E:/Duffy/2026/"                 user@server:/home/duffy/data/
```

**Option B — Full re-scrape (clean start, ~60 min):**
```bash
python scraper.py --all   # downloads all PDFs 2023–today
python main.py            # builds planning.db
```

Then start the app:
```bash
streamlit run chat_app.py --server.port 8501
```

### Weekly automation (cron)

```
# crontab -e
0 8 * * 1  cd /home/duffy/solution && python scraper.py >> logs/cron.log 2>&1
5 8 * * 1  cd /home/duffy/solution && python main.py    >> logs/cron.log 2>&1
```

Runs every Monday at 08:00 — downloads new PDFs and processes them.

---

## Project structure

```
solution/
├── scraper.py          # Downloads PDFs from Galway City Council
├── main.py             # Processes PDFs → planning.db
├── folder_walker.py    # Walks year/month/week folder structure
├── pdf_parser.py       # Extracts tables from planning PDFs
├── db_writer.py        # Writes parsed data to SQLite
├── embedder.py         # Builds ChromaDB vector embeddings
├── rag_engine.py       # Retrieves relevant context for LLM queries
├── llm_wrapper.py      # LLM provider abstraction (Groq/OpenAI/Gemini/Claude/Ollama)
├── chat_app.py         # Streamlit chat interface
├── config.py           # Paths and configuration constants
├── templates/          # Jinja2 report templates
├── .env.example        # Environment variable template
├── requirements.txt    # Python dependencies
└── run_pipeline.sh     # Linux cron script
```

---

## Scraper CLI

```bash
python scraper.py              # Download new weeks only (last 3 months)
python scraper.py --list       # List available PDFs without downloading
python scraper.py --force      # Re-download everything
python scraper.py --all        # Scan all years (first server setup only)
```
