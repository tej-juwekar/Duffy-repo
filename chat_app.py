"""
chat_app.py — Streamlit chat interface for Duffy Group planning permissions Q&A.

Run with:
    streamlit run chat_app.py

Requires:
    - .env file with LLM_PROVIDER + API key
    - state/planning.db (run main.py first)
    - chroma_db/ (run embedder.py first)
"""

import os

import streamlit as st
from datetime import datetime

from query_engine import get_database_stats, get_monthly_summary
from rag_engine import retrieve_context
from llm_wrapper import ask_llm, get_provider, is_configured

# ── Page config ──────────────────────────────────────────────────────────────

st.set_page_config(
    page_title="Duffy Group – Planning Permissions AI",
    page_icon="🏗️",
    layout="wide",
    initial_sidebar_state="expanded",
)

# ── Styling ───────────────────────────────────────────────────────────────────

st.markdown("""
<style>
    .intent-badge {
        display: inline-block;
        padding: 2px 10px;
        border-radius: 12px;
        font-size: 0.75rem;
        font-weight: 600;
        margin-bottom: 8px;
    }
    .badge-STRUCTURED  { background:#dbeafe; color:#1e40af; }
    .badge-AGGREGATE   { background:#dcfce7; color:#166534; }
    .badge-SEMANTIC    { background:#fef9c3; color:#854d0e; }
    .badge-OVERVIEW    { background:#f3e8ff; color:#6b21a8; }
    .badge-HYBRID      { background:#ffe4e6; color:#9f1239; }
    .source-card {
        background: #f8fafc;
        border-left: 3px solid #3b82f6;
        padding: 8px 12px;
        margin: 4px 0;
        border-radius: 4px;
        font-size: 0.85rem;
    }
    .flag-pill {
        display: inline-block;
        background: #fef3c7;
        color: #92400e;
        padding: 1px 8px;
        border-radius: 10px;
        font-size: 0.75rem;
        margin-left: 6px;
    }
</style>
""", unsafe_allow_html=True)

# ── Session state ─────────────────────────────────────────────────────────────

if "messages" not in st.session_state:
    st.session_state.messages = []

if "db_stats" not in st.session_state:
    try:
        st.session_state.db_stats = get_database_stats()
    except Exception:
        st.session_state.db_stats = None

# ── Sidebar ───────────────────────────────────────────────────────────────────

with st.sidebar:
    st.image("https://upload.wikimedia.org/wikipedia/commons/thumb/9/9e/Galway-arms.svg/120px-Galway-arms.svg.png",
             width=60)
    st.title("Duffy Group")
    st.caption("Galway City Council – Planning Intelligence")
    st.divider()

    # Provider badge
    provider = get_provider()
    provider_labels = {
        "ollama": f"Llama 3.2 (Local · {os.getenv('OLLAMA_HOST','').replace('http://','').split(':')[0]})",
        "openai": "GPT-4o-mini",
        "gemini": "Gemini 2.0 Flash",
        "claude": "Claude Sonnet",
        "groq":   "Llama 3.3 70B (Groq · Free)",
    }
    provider_colors = {
        "ollama": "#6366f1",
        "openai": "#10a37f",
        "gemini": "#4285F4",
        "claude": "#d97706",
        "groq":   "#22c55e",
    }
    color = provider_colors.get(provider, "#6b7280")
    label = provider_labels.get(provider, provider.upper())
    st.markdown(f"**AI Model:** <span style='color:{color};font-weight:600'>{label}</span>",
                unsafe_allow_html=True)

    if not is_configured():
        st.error("No API key found. Add it to .env file.")

    st.divider()

    # Database stats
    st.subheader("📊 Database")
    stats = st.session_state.db_stats
    if stats:
        col1, col2 = st.columns(2)
        col1.metric("Applications", stats.get("total_applications", "–"))
        col2.metric("Weeks", stats.get("total_weeks", "–"))
        col1.metric("Granted", stats.get("granted", "–"))
        col2.metric("Refused", stats.get("refused", "–"))
        st.caption(f"Data: {stats.get('data_from','?')} → {stats.get('data_to','?')}")

        top_areas = stats.get("top_areas_by_activity", [])
        if top_areas:
            st.divider()
            st.subheader("📍 Top Areas")
            for a in top_areas[:5]:
                st.markdown(f"**{a['area']}** — {a['n']} apps")
    else:
        st.warning("Database not found. Run main.py first.")

    st.divider()

    # Clear chat
    if st.button("🗑️ Clear chat", use_container_width=True):
        st.session_state.messages = []
        st.rerun()

    # Suggested questions
    st.subheader("💡 Try asking")
    suggestions = [
        "Which areas had the most applications?",
        "Show me all refused applications",
        "What large developments were received?",
        "What is the overall approval rate?",
        "Give me an overview of the latest weeks",
        "Are there any protected structure applications?",
    ]
    for s in suggestions:
        if st.button(s, use_container_width=True, key=f"sug_{s[:20]}"):
            st.session_state._pending_question = s
            st.rerun()

# ── Main area ─────────────────────────────────────────────────────────────────

st.title("🏗️ Galway Planning Permissions Q&A")
st.caption("Ask anything about planning applications — applications, areas, applicants, approvals, trends.")

# Display chat history
for msg in st.session_state.messages:
    with st.chat_message(msg["role"]):
        st.markdown(msg["content"])

        # Show sources for assistant messages
        if msg["role"] == "assistant" and msg.get("sources"):
            _render_sources(msg["sources"], msg.get("intent", ""))

# ── Source renderer ───────────────────────────────────────────────────────────

def _render_sources(records: list, intent: str):
    """Render the source records in an expandable panel."""
    if not records:
        return

    # Filter out overview/stats/week meta-records
    app_records = [r for r in records if r.get("_type") not in ("stats", "week")]
    agg_records = [r for r in records if r.get("_type") not in ("stats", "week")
                   and ("total" in r or "approval_rate_pct" in r or "received_count" in r)]

    with st.expander(f"📋 Sources ({len(records)} record(s) retrieved)", expanded=False):
        if intent:
            st.markdown(
                f'<span class="intent-badge badge-{intent}">{intent}</span>',
                unsafe_allow_html=True,
            )

        if app_records and intent not in ("AGGREGATE",):
            for r in app_records[:15]:
                flags = r.get("flags") or ""
                flag_html = f'<span class="flag-pill">{flags}</span>' if flags and flags != "None" else ""
                score = r.get("similarity_score")
                score_str = f" · similarity {score:.2f}" if score is not None else ""
                st.markdown(
                    f'<div class="source-card">'
                    f'<strong>File {r.get("file_number","?")} </strong>'
                    f'· {r.get("week_label","?")} · {r.get("source_type","?").upper()}'
                    f'{score_str}{flag_html}<br>'
                    f'<strong>{r.get("applicant","?")}</strong> · {r.get("area","?")} '
                    f'· {r.get("app_type","?")}<br>'
                    f'<span style="color:#64748b">{(r.get("description") or "")[:200]}</span>'
                    f'</div>',
                    unsafe_allow_html=True,
                )
        elif intent == "AGGREGATE":
            for r in records[:20]:
                if "area" in r and "total" in r:
                    st.markdown(f"**{r['area']}** — {r['total']} applications")
                elif "approval_rate_pct" in r:
                    st.markdown(
                        f"**{r.get('area','?')}** — "
                        f"{r.get('received',0)} received, "
                        f"{r.get('granted',0)} granted, "
                        f"{r.get('refused',0)} refused "
                        f"({r.get('approval_rate_pct','?')}% approval)"
                    )
                elif "received_count" in r:
                    st.markdown(
                        f"**{r.get('week_label','?')}** — "
                        f"recv {r.get('received_count',0)}, "
                        f"granted {r.get('granted_count',0)}, "
                        f"refused {r.get('refused_count',0)}"
                    )
        else:
            st.caption("Overview / stats query — see answer above for details.")


# ── Handle suggested question click ──────────────────────────────────────────

pending = st.session_state.pop("_pending_question", None)

# ── Chat input ────────────────────────────────────────────────────────────────

user_input = st.chat_input("Ask about Galway planning permissions…") or pending

if user_input:
    # Show user message
    st.session_state.messages.append({"role": "user", "content": user_input})
    with st.chat_message("user"):
        st.markdown(user_input)

    # Generate answer
    with st.chat_message("assistant"):
        with st.spinner("Searching planning data…"):
            try:
                # Step 1: retrieve context from databases
                rag_result = retrieve_context(user_input, max_results=20)
                intent  = rag_result["intent"]
                records = rag_result["records"]
                context = rag_result["context"]

                # Step 2: call LLM
                if not is_configured():
                    answer = (
                        "⚠️ No API key configured. Add your key to the `.env` file "
                        "and restart the app.\n\n"
                        f"**Raw data retrieved ({intent}):**\n```\n{context[:800]}\n```"
                    )
                else:
                    answer = ask_llm(user_input, context)

                st.markdown(answer)
                _render_sources(records, intent)

                # Save to history
                st.session_state.messages.append({
                    "role":    "assistant",
                    "content": answer,
                    "sources": records,
                    "intent":  intent,
                })

            except Exception as exc:
                error_msg = f"❌ Error: {exc}"
                st.error(error_msg)
                st.session_state.messages.append({
                    "role": "assistant", "content": error_msg,
                })
