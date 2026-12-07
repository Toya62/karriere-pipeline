import json
from io import BytesIO
from unittest.mock import MagicMock, patch

from src.ai.router import AIRouter


def _fake_resp(payload: dict):
    resp = MagicMock()
    resp.read.return_value = json.dumps(payload).encode("utf-8")
    resp.__enter__ = lambda s: s
    resp.__exit__ = lambda s, *a: False
    return resp


def test_matching_task_prefers_cerebras_over_gemini(monkeypatch):
    for var in (
        "GEMINI_API_KEY_2", "GEMINI_API_KEY_3", "GOOGLE_API_KEY",
        "GROQ_API_KEY", "OPENAI_API_KEY", "OPENROUTER_API_KEY",
        "MISTRAL_API_KEY", "SAMBANOVA_API_KEY", "ENABLE_GITHUB_MODELS",
    ):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("GEMINI_API_KEY", "gem-key")
    monkeypatch.setenv("CEREBRAS_API_KEY", "cb-key")

    seen_urls = []

    def fake_urlopen(req, timeout=None, context=None):
        seen_urls.append(req.full_url)
        return _fake_resp({"choices": [{"message": {"content": '{"score": 85}'}}]})

    r = AIRouter()
    with patch("src.ai.router.urllib.request.urlopen", side_effect=fake_urlopen):
        out = r.generate_content("Evaluate job JSON", task_type="matching")

    assert '"score": 85' in out
    assert seen_urls == ["https://api.cerebras.ai/v1/chat/completions"]


def test_writing_task_prefers_gemini_first(monkeypatch):
    for var in (
        "GEMINI_API_KEY_2", "GEMINI_API_KEY_3", "GOOGLE_API_KEY",
        "GROQ_API_KEY", "OPENAI_API_KEY", "OPENROUTER_API_KEY",
        "MISTRAL_API_KEY", "SAMBANOVA_API_KEY", "ENABLE_GITHUB_MODELS",
    ):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("GEMINI_API_KEY", "gem-key")
    monkeypatch.setenv("CEREBRAS_API_KEY", "cb-key")

    seen_urls = []

    def fake_urlopen(req, timeout=None, context=None):
        seen_urls.append(req.full_url)
        return _fake_resp({"candidates": [{"content": {"parts": [{"text": "\\documentclass{article}"}]}}]})

    r = AIRouter()
    with patch("src.ai.router.urllib.request.urlopen", side_effect=fake_urlopen):
        out = r.generate_content("Generate LaTeX CV", task_type="writing")

    assert "\\documentclass" in out
    assert seen_urls[0].startswith("https://generativelanguage.googleapis.com/")
