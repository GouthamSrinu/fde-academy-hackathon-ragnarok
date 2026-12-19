"""Model calls: a provider chain for text, one for vision, and Groq Whisper for speech.

Every reply is cached on disk by a hash of the request, so repeated runs of the scorer do not spend free quota.
"""
import base64
import hashlib
import json
import os
import re
import sqlite3
import threading
import time

from openai import OpenAI

from . import config

_lock = threading.Lock()
_conn = None


def _cache():
    global _conn
    if _conn is None:
        config.LLM_CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
        _conn = sqlite3.connect(str(config.LLM_CACHE_PATH), check_same_thread=False)
        _conn.execute("create table if not exists cache (k text primary key, v text, at real)")
    return _conn


def _get(key):
    with _lock:
        row = _cache().execute("select v from cache where k=?", (key,)).fetchone()
    return row[0] if row else None


def _put(key, value):
    with _lock:
        _cache().execute("insert or replace into cache values (?,?,?)", (key, value, time.time()))
        _cache().commit()


class NoModel(RuntimeError):
    """Every model in a chain failed or had no key."""


# ---------------------------------------------------------------- free-tier pacing
# Free plans limit each model by tokens per minute and requests per day (Groq: 8,000 TPM and 100 requests a day per
# model). We track both locally, pick a model with room, wait briefly when none has room, and stop spending a model's
# daily budget before it runs out so the live demo keeps working.
TPM = int(os.environ.get("LLM_TPM", "8000"))
DAILY = int(os.environ.get("LLM_DAILY_REQUESTS", "100"))
DAILY_RESERVE = int(os.environ.get("LLM_DAILY_RESERVE", "10"))
_usage = {}       # model -> [(time, tokens)]
_cooldown = {}    # model -> time when it may be used again


def _estimate(messages, max_tokens):
    chars = 0
    for m in messages:
        c = m["content"]
        chars += len(c) if isinstance(c, str) else sum(len(p.get("text", "")) + (3000 if p.get("type") == "image_url"
                                                                                else 0) for p in c)
    return int(chars / 3.6) + max_tokens


def _day_count(model):
    day = time.strftime("%Y-%m-%d")
    with _lock:
        c = _cache()
        c.execute("create table if not exists usage (day text, model text, n int, primary key (day, model))")
        row = c.execute("select n from usage where day=? and model=?", (day, model)).fetchone()
    return row[0] if row else 0


def _count_request(model):
    day = time.strftime("%Y-%m-%d")
    with _lock:
        c = _cache()
        c.execute("insert into usage values (?,?,1) on conflict(day, model) do update set n = n + 1", (day, model))
        c.commit()


# Per-provider free limits (tokens per minute, requests per day); overridable with LLM_TPM / LLM_DAILY_REQUESTS.
LIMITS = {"groq": (TPM, DAILY), "googleapis": (200000, 200), "openrouter": (100000, 45)}
_provider_of = {}


def _limits(model):
    for key, lim in LIMITS.items():
        if key in _provider_of.get(model, ""):
            return lim
    return (TPM, DAILY)


def _room(model, need):
    now = time.time()
    if _cooldown.get(model, 0) > now:
        return False
    used = sum(t for at, t in _usage.get(model, []) if now - at < 60)
    return used + need <= _limits(model)[0]


def _record(model, tokens):
    now = time.time()
    _usage[model] = [(at, t) for at, t in _usage.get(model, []) if now - at < 60] + [(now, tokens)]


def _call_chain(chain, messages, max_tokens, json_mode, temperature, max_wait=None):
    """Try models in order, skipping any without room this minute; wait (bounded) if none has room."""
    need = min(_estimate(messages, max_tokens), TPM)
    for base_url, model, _ in chain:
        _provider_of[model] = base_url
    deadline = time.time() + (max_wait if max_wait is not None else float(os.environ.get("LLM_MAX_WAIT", "50")))
    errors, failed = [], set()
    while True:
        tried_any = False
        now = time.time()
        # prefer models with room this minute (by our estimate), then the least used; Groq's own 429s are final
        order = sorted(chain, key=lambda c: (not _room(c[1], need),
                                             sum(t for at, t in _usage.get(c[1], []) if now - at < 60)))
        for base_url, model, key_env in order:
            if model in failed or _cooldown.get(model, 0) > time.time():
                continue
            key = os.environ.get(key_env, "") if key_env != "NONE" else "none"
            if not key:
                if f"{model}: no {key_env}" not in errors:
                    errors.append(f"{model}: no {key_env}")
                continue
            if key_env != "NONE" and _day_count(model) >= _limits(model)[1] - DAILY_RESERVE and \
                    not os.environ.get("LLM_USE_RESERVE"):
                if f"{model}: daily budget kept in reserve" not in errors:
                    errors.append(f"{model}: daily budget kept in reserve")
                continue
            with _lock:
                _record(model, need)
            tried_any = True
            try:
                client = OpenAI(base_url=base_url, api_key=key, timeout=config.LLM_TIMEOUT, max_retries=0)
                kwargs = dict(model=model, messages=messages, max_tokens=max_tokens, temperature=temperature)
                if json_mode:
                    kwargs["response_format"] = {"type": "json_object"}
                if "gpt-oss" in model:
                    kwargs["reasoning_effort"] = "low"
                _count_request(model)
                out = client.chat.completions.create(**kwargs)
                text = out.choices[0].message.content or ""
                text = re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()
                if text:
                    return text, model
                errors.append(f"{model}: empty reply")
                failed.add(model)
            except Exception as e:  # rate limit: cool this model down; any other error: skip it for this call
                s = str(e)
                msg = f"{model}: {type(e).__name__}"
                if "429" in s or "rate limit" in s.lower():
                    m = re.search(r"try again in (?:(\d+)m)?([\d.]+)s", s)
                    wait = (int(m.group(1) or 0) * 60 + float(m.group(2)) + 1) if m else 20
                    _cooldown[model] = time.time() + wait
                    msg += f" (rate limited for {wait:.0f}s)"
                    if wait > 120:
                        failed.add(model)  # a daily limit, not a per-minute one
                else:
                    failed.add(model)
                errors.append(msg[:160])
        if time.time() > deadline:
            break
        live = [m for _, m, k in chain if m not in failed and (k == "NONE" or os.environ.get(k))]
        if not live:
            break
        if not tried_any:
            time.sleep(1.0)  # every model is at its per-minute limit: wait for room rather than fail
    raise NoModel("; ".join(errors[-6:]) or "no model configured")


def chat(messages, max_tokens=1200, json_mode=False, temperature=0.0, cache=True):
    """Return the reply text from the first model in LLM_CHAIN that answers."""
    if config.LLM_MOCK:
        return "{}" if json_mode else "(LLM_MOCK) " + messages[-1]["content"][:200]
    key = "chat:" + hashlib.sha256(json.dumps([messages, max_tokens, json_mode, temperature]).encode()).hexdigest()
    if cache and (hit := _get(key)) is not None:
        return hit
    text, _ = _call_chain(config.LLM_CHAIN, messages, max_tokens, json_mode, temperature)
    if cache:
        _put(key, text)
    return text


def chat_json(messages, max_tokens=1200, cache=True):
    """Ask for a JSON object and parse it; tolerant of fences and stray text around it."""
    text = chat(messages, max_tokens=max_tokens, json_mode=True, cache=cache)
    return parse_json(text)


def parse_json(text):
    if not text:
        return {}
    text = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.M).strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", text, flags=re.S)
        if m:
            try:
                return json.loads(m.group(0))
            except json.JSONDecodeError:
                pass
    return {}


def vision(image_bytes, prompt, mime="image/png", max_tokens=2500):
    """Read an image with the first vision model in VISION_CHAIN. Returns the reply text."""
    if config.LLM_MOCK:
        raise NoModel("LLM_MOCK is on")
    digest = hashlib.sha256(image_bytes + prompt.encode()).hexdigest()
    key = "vision:" + digest
    if (hit := _get(key)) is not None:
        return hit
    b64 = base64.b64encode(image_bytes).decode()
    messages = [{"role": "user", "content": [
        {"type": "text", "text": prompt},
        {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}},
    ]}]
    text, _ = _call_chain(config.VISION_CHAIN, messages, max_tokens, json_mode=False, temperature=0.0, max_wait=150)
    _put(key, text)
    return text


TRANSCRIBE_PROMPT = ("Transcribe this audio verbatim, in the language spoken (Hindi words in Latin script are fine). "
                     "Output only the transcript, with no comments.")


def transcribe(audio_bytes, filename="audio.wav", verbose=False):
    """Speech to text. Groq Whisper first; if it is unavailable or out of quota, an audio-capable chat model
    (Gemini by default, ASR_CHAT_CHAIN) transcribes WAV/MP3/OGG/FLAC audio. Returns (text, language, segments)."""
    errors = []
    key_value = os.environ.get(config.ASR_KEY_ENV, "")
    if key_value:
        for model in config.ASR_MODELS:
            try:
                client = OpenAI(base_url=config.ASR_BASE_URL, api_key=key_value, timeout=60, max_retries=0)
                out = client.audio.transcriptions.create(
                    model=model, file=(filename, audio_bytes), response_format="verbose_json" if verbose else "json")
                data = out.model_dump() if hasattr(out, "model_dump") else dict(out)
                return data.get("text", "").strip(), data.get("language"), data.get("segments") or []
            except Exception as e:
                errors.append(f"{model}: {type(e).__name__}: {str(e)[:120]}")
    else:
        errors.append(f"no {config.ASR_KEY_ENV}")
    fmt = (filename.rsplit(".", 1)[-1] if "." in filename else "wav").lower()
    if fmt not in ("wav", "mp3", "ogg", "flac", "aac", "aiff"):
        raise NoModel("; ".join(errors + [f"the fallback cannot read .{fmt} audio; send WAV"]))
    b64 = base64.b64encode(audio_bytes).decode()
    messages = [{"role": "user", "content": [
        {"type": "text", "text": TRANSCRIBE_PROMPT},
        {"type": "input_audio", "input_audio": {"data": b64, "format": fmt}}]}]
    try:
        text, model = _call_chain(config.ASR_CHAT_CHAIN, messages, 1200, json_mode=False, temperature=0.0, max_wait=40)
        return text.strip(), None, []
    except NoModel as e:
        errors.append(str(e))
    raise NoModel("; ".join(errors))


def available():
    """Which chains have at least one key configured."""
    def has(chain):
        return any(k == "NONE" or os.environ.get(k) for _, _, k in chain)
    return {"llm": has(config.LLM_CHAIN), "vision": has(config.VISION_CHAIN),
            "asr": bool(os.environ.get(config.ASR_KEY_ENV)) or has(config.ASR_CHAT_CHAIN), "mock": config.LLM_MOCK}
