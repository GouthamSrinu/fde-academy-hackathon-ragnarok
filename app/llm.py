"""One way to call a model: Groq, then OpenRouter, then Gemini, using whichever keys are set.

    complete("question")                        -> text
    complete(messages, json_schema={...})       -> dict

Environment: GROQ_API_KEY, OPENROUTER_API_KEY, GEMINI_API_KEY, and optionally GROQ_MODEL, OPENROUTER_MODEL,
GEMINI_MODEL. Set LLM_CACHE=0 to turn off the disk cache that saves rate limits on repeated scorer runs.
"""
import hashlib
import json
import logging
import os
import time

from openai import OpenAI

log = logging.getLogger("llm")
log.setLevel(logging.INFO)
if not log.handlers:
    log.addHandler(logging.StreamHandler())

# name, base URL, key variable, model variable, default model (model IDs change: override in app/.env)
PROVIDERS = (
    ("groq", "https://api.groq.com/openai/v1", "GROQ_API_KEY", "GROQ_MODEL", "openai/gpt-oss-20b"),
    ("openrouter", "https://openrouter.ai/api/v1", "OPENROUTER_API_KEY", "OPENROUTER_MODEL", "google/gemma-4-31b-it:free"),
    ("gemini", "https://generativelanguage.googleapis.com/v1beta/openai/", "GEMINI_API_KEY", "GEMINI_MODEL", "gemini-2.5-flash"),
)
TIMEOUT = 20  # seconds per call
BUDGET = 50   # seconds for one complete(), inside the 60 the contract allows a question
CACHE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".llm_cache")


class LLMError(Exception):
    """A provider was configured and none of them gave a usable reply."""


def configured():
    return [(name, url, os.environ[key], os.environ.get(model_var) or default)
            for name, url, key, model_var, default in PROVIDERS if os.environ.get(key)]


def _client(url, key, timeout):
    return OpenAI(base_url=url, api_key=key, timeout=timeout, max_retries=0)


def _call(messages, deadline):
    errors = []
    for name, url, key, model in configured():
        for attempt in (1, 2):
            left = deadline - time.monotonic()
            if left <= 1:
                raise LLMError("out of time; " + "; ".join(errors))
            try:
                out = _client(url, key, min(TIMEOUT, left)).chat.completions.create(
                    model=model, messages=messages, temperature=0, max_tokens=1500)
                text = (out.choices[0].message.content or "").strip()
                if not text:
                    raise ValueError("empty reply")
                log.info("answered by %s (%s)", name, model)
                return text
            except Exception as e:
                errors.append(f"{name} attempt {attempt}: {type(e).__name__}")
                log.warning("%s", errors[-1])
    raise LLMError("; ".join(errors))


def _parse(text, schema):
    start, end = text.find("{"), text.rfind("}")  # tolerates ``` fences and chatter around the object
    if start < 0 or end < start:
        raise ValueError("no JSON object in the reply")
    data = json.loads(text[start:end + 1])
    missing = [k for k in (schema or {}).get("required", []) if k not in data]
    if missing:
        raise ValueError(f"missing keys: {missing}")
    return data


def complete(messages, json_schema=None):
    """The model's reply, or None when no key is configured. Raises LLMError when every provider fails."""
    if not configured():
        return None
    if isinstance(messages, str):
        messages = [{"role": "user", "content": messages}]
    if json_schema is not None:
        messages = messages + [{"role": "system", "content": "Reply with one JSON object and nothing else, "
                                "matching this schema: " + json.dumps(json_schema)}]

    cache = None
    if os.environ.get("LLM_CACHE", "1") != "0":
        key = json.dumps([[p[0], p[3]] for p in configured()] + messages, sort_keys=True)
        cache = os.path.join(CACHE_DIR, hashlib.sha256(key.encode()).hexdigest() + ".json")
        if os.path.exists(cache):
            with open(cache, encoding="utf-8") as f:
                return json.load(f)

    deadline = time.monotonic() + BUDGET
    text = _call(messages, deadline)
    if json_schema is None:
        result = text
    else:
        try:
            result = _parse(text, json_schema)
        except ValueError as e:  # one repair attempt, showing the model what was wrong
            text = _call(messages + [{"role": "assistant", "content": text},
                                     {"role": "user", "content": f"That did not parse: {e}. Send the JSON object only."}],
                         deadline)
            try:
                result = _parse(text, json_schema)
            except ValueError as again:
                raise LLMError(f"unparseable JSON twice: {again}") from again

    if cache:
        os.makedirs(CACHE_DIR, exist_ok=True)
        with open(cache, "w", encoding="utf-8") as f:
            json.dump(result, f)
    return result
