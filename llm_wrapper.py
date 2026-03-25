"""
llm_wrapper.py — Pluggable LLM backend for the planning permissions chatbot.

Supports four providers, configured via .env:
  LLM_PROVIDER = ollama   → Llama 3.2 on local network (no API key needed)
  LLM_PROVIDER = openai   → GPT-4o-mini
  LLM_PROVIDER = claude   → claude-sonnet-4-6
  LLM_PROVIDER = gemini   → gemini-2.0-flash

Each provider has the same interface: ask(question, context) -> str

Usage:
    from llm_wrapper import ask_llm
    answer = ask_llm("Which areas had the most applications?", context_str)

Environment variables (put in .env file):
    LLM_PROVIDER=ollama
    OLLAMA_HOST=http://192.168.0.201:11434   # your Ollama server
    OLLAMA_MODEL=llama3.2:latest             # model to use

    # Cloud providers (only needed if not using Ollama):
    OPENAI_API_KEY=sk-...
    ANTHROPIC_API_KEY=sk-ant-...
    GOOGLE_API_KEY=AIza...
"""

import logging
import os
from pathlib import Path

import requests
from dotenv import load_dotenv

# Load .env from the solution directory
load_dotenv(Path(__file__).parent / ".env")

logger = logging.getLogger(__name__)

# ── System prompt (shared across all providers) ──────────────────────────────

SYSTEM_PROMPT = """You are a Galway City Council planning permissions analyst for Duffy Group.

Your job is to answer questions about planning applications using ONLY the data provided below.

Rules:
- Always cite specific file numbers (e.g. "File 26/3") when referencing applications.
- Always mention the week label (e.g. "week of 02 Feb 2026 to 06 Feb 2026").
- If the data does not contain enough information to answer, say so clearly.
- Keep answers concise and factual. Use bullet points for lists.
- Do not speculate or invent information not present in the data.
- When mentioning approval rates or statistics, quote the exact numbers from the data.
- If asked about trends, reference the specific weeks and counts provided.
"""


# ── Provider configs ─────────────────────────────────────────────────────────

_OPENAI_MODEL  = "gpt-4o-mini"             # cheap, fast, good for structured Q&A
_CLAUDE_MODEL  = "claude-sonnet-4-6"       # best reasoning for complex analytics
_GEMINI_MODEL  = "gemini-2.0-flash"        # fast, free tier available
_GROQ_MODEL    = "llama-3.3-70b-versatile" # free tier, fast, same Llama family
_OLLAMA_HOST   = None                      # read from .env at call time
_OLLAMA_MODEL  = None                      # read from .env at call time


# ── Public API ───────────────────────────────────────────────────────────────

def ask_llm(question: str, context: str,
            provider: str = None,
            max_tokens: int = 1024) -> str:
    """
    Send question + context to the configured LLM and return the answer string.

    Args:
        question:   The user's question.
        context:    Assembled planning data context (from rag_engine.assemble_context).
        provider:   Override the .env LLM_PROVIDER setting.
        max_tokens: Maximum response length.

    Returns:
        The LLM's answer as a plain string.
    """
    provider = (provider or os.getenv("LLM_PROVIDER", "openai")).lower().strip()

    prompt = _build_prompt(question, context)

    logger.info(f"LLM call: provider={provider}  question_len={len(question)}"
                f"  context_len={len(context)}")

    try:
        if provider == "ollama":
            return _ask_ollama(prompt, max_tokens)
        elif provider == "openai":
            return _ask_openai(prompt, max_tokens)
        elif provider in ("claude", "anthropic"):
            return _ask_claude(prompt, max_tokens)
        elif provider in ("gemini", "google"):
            return _ask_gemini(prompt, max_tokens)
        elif provider == "groq":
            return _ask_groq(prompt, max_tokens)
        else:
            raise ValueError(f"Unknown LLM_PROVIDER: '{provider}'. "
                             f"Choose: ollama / openai / claude / gemini / groq")
    except Exception as exc:
        logger.error(f"LLM call failed ({provider}): {exc}")
        return f"[LLM error: {exc}]\n\nData context:\n{context[:500]}..."


def get_provider() -> str:
    """Return the currently configured LLM provider name."""
    return os.getenv("LLM_PROVIDER", "openai").lower()


def is_configured() -> bool:
    """Return True if the current provider is ready to use."""
    p = get_provider()
    if p == "ollama":
        return bool(os.getenv("OLLAMA_HOST"))   # no API key needed
    if p == "openai":
        return bool(os.getenv("OPENAI_API_KEY"))
    if p in ("claude", "anthropic"):
        return bool(os.getenv("ANTHROPIC_API_KEY"))
    if p in ("gemini", "google"):
        return bool(os.getenv("GOOGLE_API_KEY"))
    if p == "groq":
        return bool(os.getenv("GROQ_API_KEY"))
    return False


# ── Prompt builder ───────────────────────────────────────────────────────────

def _build_prompt(question: str, context: str) -> str:
    return f"""DATA (Galway City Council planning applications):
---
{context}
---

QUESTION: {question}"""


# ── Ollama (local network) ───────────────────────────────────────────────────

def _ask_ollama(prompt: str, max_tokens: int) -> str:
    host  = os.getenv("OLLAMA_HOST", "http://192.168.0.201:11434").rstrip("/")
    model = os.getenv("OLLAMA_MODEL", "llama3.2:latest")

    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user",   "content": prompt},
        ],
        "stream": False,
        "options": {
            "temperature": 0.1,
            "num_predict": max_tokens,
        },
    }

    resp = requests.post(f"{host}/api/chat", json=payload, timeout=120)
    resp.raise_for_status()
    return resp.json()["message"]["content"].strip()


# ── OpenAI ───────────────────────────────────────────────────────────────────

def _ask_openai(prompt: str, max_tokens: int) -> str:
    try:
        from openai import OpenAI
    except ImportError:
        raise ImportError("openai package not installed. Run: pip install openai")

    api_key = os.getenv("OPENAI_API_KEY")
    if not api_key:
        raise ValueError("OPENAI_API_KEY not set in .env")

    client = OpenAI(api_key=api_key)
    response = client.chat.completions.create(
        model=_OPENAI_MODEL,
        messages=[
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user",   "content": prompt},
        ],
        max_tokens=max_tokens,
        temperature=0.1,   # low temperature = more factual, less creative
    )
    return response.choices[0].message.content.strip()


# ── Claude (Anthropic) ───────────────────────────────────────────────────────

def _ask_claude(prompt: str, max_tokens: int) -> str:
    try:
        import anthropic
    except ImportError:
        raise ImportError("anthropic package not installed. Run: pip install anthropic")

    api_key = os.getenv("ANTHROPIC_API_KEY")
    if not api_key:
        raise ValueError("ANTHROPIC_API_KEY not set in .env")

    client = anthropic.Anthropic(api_key=api_key)
    message = client.messages.create(
        model=_CLAUDE_MODEL,
        max_tokens=max_tokens,
        system=SYSTEM_PROMPT,
        messages=[
            {"role": "user", "content": prompt},
        ],
    )
    return message.content[0].text.strip()


# ── Groq (cloud, free tier, Llama family) ────────────────────────────────────

def _ask_groq(prompt: str, max_tokens: int) -> str:
    try:
        from openai import OpenAI
    except ImportError:
        raise ImportError("openai package not installed. Run: pip install openai")

    api_key = os.getenv("GROQ_API_KEY")
    if not api_key:
        raise ValueError("GROQ_API_KEY not set in .env")

    client = OpenAI(api_key=api_key, base_url="https://api.groq.com/openai/v1")
    response = client.chat.completions.create(
        model=os.getenv("GROQ_MODEL", _GROQ_MODEL),
        messages=[
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user",   "content": prompt},
        ],
        max_tokens=max_tokens,
        temperature=0.1,
    )
    return response.choices[0].message.content.strip()


# ── Gemini (Google) ──────────────────────────────────────────────────────────

def _ask_gemini(prompt: str, max_tokens: int) -> str:
    try:
        from google import genai
        from google.genai import types
    except ImportError:
        raise ImportError(
            "google-genai not installed. "
            "Run: pip install google-genai"
        )

    api_key = os.getenv("GOOGLE_API_KEY")
    if not api_key:
        raise ValueError("GOOGLE_API_KEY not set in .env")

    client = genai.Client(api_key=api_key)
    response = client.models.generate_content(
        model=_GEMINI_MODEL,
        contents=prompt,
        config=types.GenerateContentConfig(
            system_instruction=SYSTEM_PROMPT,
            max_output_tokens=max_tokens,
            temperature=0.1,
        ),
    )
    return response.text.strip()
