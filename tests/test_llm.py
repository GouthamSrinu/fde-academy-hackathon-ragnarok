"""The provider chain, with fake providers. Run from the repository folder:  pytest tests/"""
import os
import sys
from types import SimpleNamespace

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app"))

import llm  # noqa: E402


@pytest.fixture
def fake(monkeypatch, tmp_path):
    """Providers reply from a script: a string is a reply, an exception is raised. Returns the call log."""
    script, calls = {}, []

    def client(url, key, timeout):
        def create(**kw):
            calls.append(key)
            item = script[key].pop(0)
            if isinstance(item, Exception):
                raise item
            return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=item))])
        return SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))

    for _, _, key, _, _ in llm.PROVIDERS:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(llm, "_client", client)
    monkeypatch.setattr(llm, "CACHE_DIR", str(tmp_path))

    def setup(**providers):
        for name, items in providers.items():
            monkeypatch.setenv(f"{name.upper()}_API_KEY", name)
            script[name] = list(items)
        return calls
    return setup


def test_no_key_gives_none(fake):
    fake()
    assert llm.complete("hello") is None


def test_retries_once_then_falls_through(fake):
    calls = fake(groq=[TimeoutError(), TimeoutError()], openrouter=["from the fallback"])
    assert llm.complete("hello") == "from the fallback"
    assert calls == ["groq", "groq", "openrouter"]


def test_empty_reply_counts_as_failure(fake):
    fake(groq=["", ""], gemini=["ok"])
    assert llm.complete("hello") == "ok"


def test_all_failing_raises(fake):
    fake(groq=[TimeoutError(), TimeoutError()])
    with pytest.raises(llm.LLMError):
        llm.complete("hello")


def test_json_is_repaired_once(fake):
    calls = fake(groq=["not json", '```json\n{"a": 1}\n```'])
    assert llm.complete("hello", json_schema={"required": ["a"]}) == {"a": 1}
    assert len(calls) == 2


def test_cache_saves_a_call_and_can_be_turned_off(fake, monkeypatch):
    calls = fake(groq=["first", "second"])
    assert llm.complete("same") == llm.complete("same") == "first"
    assert len(calls) == 1
    monkeypatch.setenv("LLM_CACHE", "0")
    assert llm.complete("same") == "second"
