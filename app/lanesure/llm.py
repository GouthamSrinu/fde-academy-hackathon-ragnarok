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


def _call_chain(chain, messages, max_tokens, json_mode, temperature):
    errors = []
    for base_url, model, key_env in chain:
        key = os.environ.get(key_env, "") if key_env != "NONE" else "none"
        if not key:
            errors.append(f"{model}: no {key_env}")
            continue
        for attempt in (1, 2):
            try:
                client = OpenAI(base_url=base_url, api_key=key, timeout=config.LLM_TIMEOUT, max_retries=0)
                kwargs = dict(model=model, messages=messages, max_tokens=max_tokens, temperature=temperature)
                if json_mode:
                    kwargs["response_format"] = {"type": "json_object"}
                out = client.chat.completions.create(**kwargs)
                text = out.choices[0].message.content or ""
                if text.strip():
                    return text, model
                errors.append(f"{model}: empty reply")
                break
            except Exception as e:  # rate limit, timeout, bad model id: try again once, then the next model
                msg = f"{model}: {type(e).__name__}"
                if "429" in str(e) or "rate" in str(e).lower():
                    msg += " (rate limited)"
                errors.append(msg)
                if attempt == 1 and ("429" in str(e) or "timeout" in str(e).lower()):
                    time.sleep(1.5)
                    continue
                break
    raise NoModel("; ".join(errors) or "no model configured")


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
    text, _ = _call_chain(config.VISION_CHAIN, messages, max_tokens, json_mode=False, temperature=0.0)
    _put(key, text)
    return text


def transcribe(audio_bytes, filename="audio.wav", verbose=False):
    """Speech to text with Groq Whisper. Returns (text, language, segments)."""
    key_value = os.environ.get(config.ASR_KEY_ENV, "")
    if not key_value:
        raise NoModel(f"no {config.ASR_KEY_ENV} for speech to text")
    errors = []
    for model in config.ASR_MODELS:
        try:
            client = OpenAI(base_url=config.ASR_BASE_URL, api_key=key_value, timeout=60, max_retries=0)
            out = client.audio.transcriptions.create(
                model=model, file=(filename, audio_bytes), response_format="verbose_json" if verbose else "json")
            data = out.model_dump() if hasattr(out, "model_dump") else dict(out)
            return data.get("text", "").strip(), data.get("language"), data.get("segments") or []
        except Exception as e:
            errors.append(f"{model}: {type(e).__name__}: {str(e)[:120]}")
    raise NoModel("; ".join(errors))


def available():
    """Which chains have at least one key configured."""
    def has(chain):
        return any(k == "NONE" or os.environ.get(k) for _, _, k in chain)
    return {"llm": has(config.LLM_CHAIN), "vision": has(config.VISION_CHAIN),
            "asr": bool(os.environ.get(config.ASR_KEY_ENV)), "mock": config.LLM_MOCK}
