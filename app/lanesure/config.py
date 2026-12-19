"""Settings for the LaneSure claims assistant. Everything can be overridden by environment variables.

Keys live in app/.env (git-ignored) or in the host's environment. A variable already set in the environment wins over
app/.env, so a judge's DATA_DIR always applies.
"""
import os
import tempfile
from datetime import date
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent.parent
REPO_DIR = APP_DIR.parent

_ENV = APP_DIR / ".env"
if _ENV.exists():
    for _line in _ENV.read_text(encoding="utf-8-sig").splitlines():
        _key, _eq, _val = _line.strip().partition("=")
        if _eq and not _key.startswith("#") and _val.strip():
            os.environ.setdefault(_key.strip(), _val.strip())


# Accept either spelling of the OpenRouter key variable.
if not os.environ.get("OPENROUTER_API_KEY") and os.environ.get("OPEN_ROUTER_API_KEY"):
    os.environ["OPENROUTER_API_KEY"] = os.environ["OPEN_ROUTER_API_KEY"]


def _path(name, default):
    return Path(os.environ.get(name) or default).resolve()


DATA_DIR = _path("DATA_DIR", REPO_DIR / "data")
DOCS_DIR = DATA_DIR / "documents"
DB_PATH = DATA_DIR / "database" / "lanesure_claims.db"

# The scenario date. Never use the server clock: questions about "today" mean this day.
TODAY = date.fromisoformat(os.environ.get("TODAY", "2026-12-18"))

# Committed cache of expensive extractions (OCR, vision, speech), keyed by file content hash.
CACHE_DIR = _path("CACHE_DIR", REPO_DIR / "cache")
# Rebuilt at every start from DATA_DIR. /tmp is the only writable folder on Cloud Run.
INDEX_PATH = _path("INDEX_PATH", Path(tempfile.gettempdir()) / "lanesure_index.db")
# Local cache of model replies, so repeated evaluation runs do not spend free quota.
LLM_CACHE_PATH = _path("LLM_CACHE_PATH", REPO_DIR / ".cache" / "llm_cache.sqlite")

# Language models, tried in order: base_url|model|NAME_OF_KEY_VARIABLE. Model IDs change: check each provider's list.
# Providers are interleaved so one free quota running low does not stall answers.
DEFAULT_LLM_CHAIN = ",".join([
    "https://api.groq.com/openai/v1|openai/gpt-oss-120b|GROQ_API_KEY",
    "https://generativelanguage.googleapis.com/v1beta/openai|gemini-3.1-flash-lite|GEMINI_API_KEY",
    "https://api.groq.com/openai/v1|openai/gpt-oss-20b|GROQ_API_KEY",
    "https://generativelanguage.googleapis.com/v1beta/openai|gemini-flash-lite-latest|GEMINI_API_KEY",
    "https://api.groq.com/openai/v1|qwen/qwen3.8-27b|GROQ_API_KEY",
    "https://openrouter.ai/api/v1|google/gemma-4-31b-it:free|OPENROUTER_API_KEY",
    "https://openrouter.ai/api/v1|z-ai/glm-5.3:free|OPENROUTER_API_KEY",
])
DEFAULT_VISION_CHAIN = ",".join([
    "https://generativelanguage.googleapis.com/v1beta/openai|gemini-3.1-flash-lite|GEMINI_API_KEY",
    "https://api.groq.com/openai/v1|qwen/qwen3.8-27b|GROQ_API_KEY",
    "https://openrouter.ai/api/v1|google/gemma-4-31b-it:free|OPENROUTER_API_KEY",
])


def _chain(name, default):
    return [tuple(m.strip().split("|")) for m in (os.environ.get(name) or default).split(",") if m.count("|") == 2]


LLM_CHAIN = _chain("LLM_CHAIN", DEFAULT_LLM_CHAIN)
VISION_CHAIN = _chain("VISION_CHAIN", DEFAULT_VISION_CHAIN)
ASR_BASE_URL = os.environ.get("ASR_BASE_URL", "https://api.groq.com/openai/v1")
ASR_MODELS = [m.strip() for m in os.environ.get("ASR_MODELS", "whisper-large-v3,whisper-large-v3-turbo").split(",") if m.strip()]
ASR_KEY_ENV = os.environ.get("ASR_KEY_ENV", "GROQ_API_KEY")
# Fallback speech-to-text when Groq Whisper is unavailable: a chat model that accepts audio (free on Gemini;
# OpenRouter's audio models need paid credit, so they are not in the default).
ASR_CHAT_CHAIN = _chain("ASR_CHAT_CHAIN", ",".join([
    "https://generativelanguage.googleapis.com/v1beta/openai|gemini-3.1-flash-lite|GEMINI_API_KEY",
    "https://generativelanguage.googleapis.com/v1beta/openai|gemini-flash-lite-latest|GEMINI_API_KEY",
]))

LLM_MOCK = bool(os.environ.get("LLM_MOCK"))
LLM_TIMEOUT = float(os.environ.get("LLM_TIMEOUT", "25"))

EMBED_MODEL = os.environ.get("EMBED_MODEL", "BAAI/bge-small-en-v1.5")
RERANK_MODEL = os.environ.get("RERANK_MODEL", "cross-encoder/ms-marco-MiniLM-L-6-v2")
USE_EMBEDDINGS = os.environ.get("USE_EMBEDDINGS", "1") != "0"
USE_RERANKER = os.environ.get("USE_RERANKER", "1") != "0"

PORT = int(os.environ.get("PORT", "8000"))
