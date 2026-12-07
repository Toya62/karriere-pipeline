import json
import urllib.error
from io import BytesIO
from unittest.mock import MagicMock, patch

import src.ai.router as router_mod
from src.ai.router import AIRouter, get_router_status


def _fake_chat_resp(text: str):
    body = json.dumps({"choices": [{"message": {"content": text}}]}).encode("utf-8")
    resp = MagicMock()
    resp.read.return_value = body
    resp.__enter__ = lambda s: s
    resp.__exit__ = lambda s, *a: False
    return resp


def test_openrouter_uses_free_model_and_longer_latex_timeout(monkeypatch):
    for var in (
        "GEMINI_API_KEY", "GEMINI_API_KEY_2", "GEMINI_API_KEY_3", "GOOGLE_API_KEY",
        "GROQ_API_KEY", "OPENAI_API_KEY", "CEREBRAS_API_KEY", "MISTRAL_API_KEY",
        "SAMBANOVA_API_KEY", "ENABLE_GITHUB_MODELS", "GITHUB_MODELS_TOKEN",
    ):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("OPENROUTER_API_KEY", "or-test-key")

    seen = {}

    def fake_urlopen(req, timeout=None, context=None):
        seen["url"] = req.full_url
        seen["timeout"] = timeout
        seen["payload"] = json.loads(req.data.decode("utf-8"))
        return _fake_chat_resp("\\documentclass{article}")

    r = AIRouter()
    with patch("src.ai.router.urllib.request.urlopen", side_effect=fake_urlopen):
        out = r.generate_content("Generate LaTeX CV")

    assert "\\documentclass" in out
    assert seen["payload"]["model"].endswith(":free")
    assert seen["timeout"] >= 40


def test_free_providers_registered_and_fallback_on_gemini_429(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "gem-key")
    monkeypatch.setenv("CEREBRAS_API_KEY", "cb-key")
    monkeypatch.setenv("MISTRAL_API_KEY", "mis-key")
    monkeypatch.setenv("SAMBANOVA_API_KEY", "sn-key")
    monkeypatch.setenv("GITHUB_TOKEN", "gh-tok")
    monkeypatch.setenv("ENABLE_GITHUB_MODELS", "true")
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)

    router_mod._router_instance = None
    try:
        status = get_router_status()
        for p in ("gemini", "cerebras", "mistral", "sambanova", "github_models"):
            assert p in status["providers"]

        r = AIRouter()

        def fake_urlopen(req, timeout=None, context=None):
            if "generativelanguage.googleapis.com" in req.full_url:
                raise urllib.error.HTTPError(req.full_url, 429, "Too Many Requests", {}, BytesIO(b"{}"))
            return _fake_chat_resp('{"score": 88}')

        with patch("src.ai.router.urllib.request.urlopen", side_effect=fake_urlopen):
            out = r.generate_content("Evaluate job JSON")

        assert '"score": 88' in out
        assert r.last_provider_used != ""
        assert not r.last_provider_used.startswith("gemini")
    finally:
        router_mod._router_instance = None
