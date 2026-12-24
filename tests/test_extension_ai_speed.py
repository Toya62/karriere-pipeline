"""Audit tests for extension portal coverage, truthful prompts, and faster AI calls."""

import io
import json
import pathlib
import urllib.error
import urllib.request
from unittest.mock import MagicMock, patch

import pytest

from src.ai.router import AIRouter

MANIFEST = json.loads(pathlib.Path("extension/manifest.json").read_text(encoding="utf-8"))


class _FakeResponse:
    status = 200

    def __init__(self, payload=None):
        self._payload = payload or {"candidates": [{"content": {"parts": [{"text": "ok"}]}}]}

    def read(self):
        return json.dumps(self._payload).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def _http_error(code, message="error"):
    body = json.dumps({"error": {"message": message}}).encode("utf-8")
    return urllib.error.HTTPError(
        url="https://generativelanguage.googleapis.com",
        code=code,
        msg="error",
        hdrs={},
        fp=io.BytesIO(body),
    )


def test_manifest_and_shared_engine_cover_all_database_portals():
    from src.scrapers.routing import ALL_PORTALS

    matches = MANIFEST["content_scripts"][0]["matches"]
    host_patterns = {
        "linkedin": "https://*.linkedin.com/*",
        "indeed": "https://*.indeed.com/*",
        "ba": "https://*.arbeitsagentur.de/*",
        "bund": "https://*.bund.de/*",
        "xing": "https://*.xing.com/*",
        "personio": "https://*.jobs.personio.de/*",
        "ashby": "https://*.ashbyhq.com/*",
        "greenhouse": "https://*.greenhouse.io/*",
        "arbeitnow": "https://*.arbeitnow.com/*",
        "freehire": "https://*.freehire.me/*",
    }
    for portal in ALL_PORTALS:
        assert portal in host_patterns
        assert host_patterns[portal] in matches, f"Missing manifest host for {portal}"
    assert "https://*.stepstone.de/*" in matches

    # Shared engine is loaded before content.js and popup.js uses it too.
    assert MANIFEST["content_scripts"][0]["js"][:2] == ["form_engine.js", "content.js"]
    engine_js = pathlib.Path("extension/form_engine.js").read_text(encoding="utf-8")
    content_js = pathlib.Path("extension/content.js").read_text(encoding="utf-8")
    popup_html = pathlib.Path("extension/popup.html").read_text(encoding="utf-8")
    for portal in ALL_PORTALS + ["stepstone"]:
        assert f'id: "{portal}"' in engine_js
    assert "SarathiFormEngine" in content_js
    assert "form_engine.js" in popup_html


def test_manifest_version_matches_popup_and_docs():
    version = MANIFEST["version"]
    popup_html = pathlib.Path("extension/popup.html").read_text(encoding="utf-8")
    readme = pathlib.Path("extension/README.md").read_text(encoding="utf-8")
    assert f"v{version}" in popup_html
    assert f"v{version}" in readme


@pytest.mark.parametrize(
    "model, expected_thinking",
    [
        ("gemini-3.5-flash-lite", {"thinkingLevel": "minimal"}),
        ("gemini-3.1-flash-lite", {"thinkingBudget": 0}),
        ("gemini-3-flash-preview", {"thinkingBudget": 0}),
    ],
)
def test_gemini_fast_config_uses_thinking_control_token_cap_and_short_timeout(model, expected_thinking):
    router = AIRouter()
    captured = {}

    def fake_urlopen(req, timeout=None, context=None):
        captured["url"] = req.full_url
        captured["payload"] = json.loads(req.data.decode("utf-8"))
        captured["timeout"] = timeout
        captured["headers"] = {k.lower(): v for k, v in req.header_items()}
        return _FakeResponse()

    with patch("src.ai.router.urllib.request.urlopen", side_effect=fake_urlopen):
        text = router._call_gemini("hello", model=model, key="AIzaTestKey", max_tokens=300, fast=True)

    assert text == "ok"
    gen_config = captured["payload"]["generationConfig"]
    assert gen_config["maxOutputTokens"] == 300
    assert gen_config["thinkingConfig"] == expected_thinking
    assert captured["timeout"] == 12
    assert captured["headers"]["x-goog-api-key"] == "AIzaTestKey"
    assert "AIzaTestKey" not in captured["url"]


def test_router_clear_no_provider_error():
    router = AIRouter()
    router.keys = {}
    with pytest.raises(RuntimeError) as exc:
        router.generate_content("p")
    message = str(exc.value)
    assert "All AI Router providers failed" in message
    assert "No AI provider configured" in message
    assert "Profile → AI Keys" in message


def test_form_resolver_prompt_is_truthful_and_uses_fast_gemini():
    from src.ai.form_resolver import resolve_form_fields

    captured = {}
    mock_response = MagicMock()
    mock_response.text = '{"resolutions": []}'
    mock_client = MagicMock()

    def fake_generate_content(**kwargs):
        captured.update(kwargs)
        return mock_response

    mock_client.models.generate_content.side_effect = fake_generate_content
    fields = [{"field_id": "f1", "id": "q", "label": "Favorite color", "name": "q", "tag": "input"}]
    profile = {"personal_info": {"name": "Clara Schumann"}, "job_search_preferences": {}}

    with patch("src.ai.matcher.get_gemini_client", return_value=mock_client) as mock_getter:
        result = resolve_form_fields(
            fields=fields,
            job_context={"company": "Acme", "position": "Dev"},
            candidate_profile=profile,
            candidate_name="Clara Schumann",
        )

    assert result["success"] is True
    mock_getter.assert_called_once_with(timeout_ms=12000)
    assert captured["config"]["max_output_tokens"] == 2048
    prompt = captured["contents"]
    for forbidden in [
        "10115",
        "Berlin",
        "Germany",
        "Essen",
        "45144",
        "Toyanath",
        "LinkedIn",
        "65.000",
        "2–3 years",
        "up to 20%",
        "Immediate",
        "negotiable",
        "short notice",
        "Master's Degree",
        'choose "No"',
    ]:
        assert forbidden not in prompt, f"Hardcoded default leaked into prompt: {forbidden}"
    assert "Clara Schumann" in prompt
    assert "not provided" in prompt



def test_form_resolver_fallback_uses_fast_flags_and_surfaces_clear_error():
    from src.ai.form_resolver import resolve_form_fields

    mock_router = MagicMock()
    mock_router.generate_content.side_effect = RuntimeError(
        "All AI Router providers failed. Errors: No AI provider configured."
    )
    fields = [{"field_id": "f1", "id": "q", "label": "Favorite color", "name": "q", "tag": "input"}]

    with patch("src.ai.matcher.get_gemini_client", return_value=None), \
         patch("src.ai.router.get_ai_router", return_value=mock_router):
        result = resolve_form_fields(fields, {})

    assert result["success"] is False
    assert "No AI provider configured" in result["error"]
    kwargs = mock_router.generate_content.call_args.kwargs
    assert kwargs["fast"] is True
    assert kwargs["max_tokens"] == 2048


def test_form_copilot_prompt_is_truthful_and_uses_fast_gemini():
    from src.generators.form_copilot import generate_form_answer

    captured = {}
    mock_response = MagicMock()
    mock_response.text = "My notice period is listed in my CV."
    mock_client = MagicMock()

    def fake_generate_content(**kwargs):
        captured.update(kwargs)
        return mock_response

    mock_client.models.generate_content.side_effect = fake_generate_content
    profile = {"personal_info": {"name": "Clara Schumann"}}

    with patch("src.ai.matcher.get_gemini_client", return_value=mock_client) as mock_getter:
        result = generate_form_answer(
            question="When can you start?",
            company="Acme",
            position="Dev",
            candidate_profile=profile,
            candidate_name="Clara Schumann",
        )

    assert result["success"] is True
    mock_getter.assert_called_once_with(timeout_ms=10000)
    assert captured["config"]["max_output_tokens"] == 400
    prompt = captured["contents"]
    for forbidden in [
        "60.000",
        "B2 (aktiv",
        "relocate anywhere",
        "Immediately available",
        "onboard quickly",
        "Toyanath's",
        "C1 (fluent)",
    ]:
        assert forbidden not in prompt, f"Hardcoded claim leaked into copilot prompt: {forbidden}"
    assert "Clara Schumann" in prompt


def test_key_validation_uses_current_model_then_falls_back_on_404():
    from src.dashboard.routers.ai_keys import test_gemini_key_live

    calls = []

    class _Resp:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    def fake_urlopen(req, timeout=None, context=None):
        calls.append(req)
        if len(calls) == 1:
            raise _http_error(404, "models/gemini-3.5-flash-lite is not found")
        return _Resp()

    with patch("src.dashboard.routers.ai_keys.urllib.request.urlopen", side_effect=fake_urlopen):
        ok, err, code = test_gemini_key_live("AIzaSyFakeKey1234567890")

    assert (ok, code) == (True, 200)
    assert "gemini-3.5-flash-lite" in calls[0].full_url
    assert "gemini-2.5-flash-lite" in calls[1].full_url
    for req in calls:
        headers = {k.lower(): v for k, v in req.header_items()}
        assert headers.get("x-goog-api-key") == "AIzaSyFakeKey1234567890"
        assert "key=" not in req.full_url.lower()


def test_key_validation_stops_on_auth_error_without_trying_second_model():
    from src.dashboard.routers.ai_keys import test_gemini_key_live

    calls = []

    def fake_urlopen(req, timeout=None, context=None):
        calls.append(req)
        raise _http_error(403, "API key not valid")

    with patch("src.dashboard.routers.ai_keys.urllib.request.urlopen", side_effect=fake_urlopen):
        ok, err, code = test_gemini_key_live("AIzaSyFakeKey1234567890")

    assert ok is False
    assert code == 403
    assert len(calls) == 1
    assert "API key not valid" in err


def test_get_gemini_client_supports_timeout(monkeypatch):
    from src.ai import matcher

    monkeypatch.setenv("GEMINI_API_KEY", "AIzaTestKey")
    with patch("src.ai.matcher.genai.Client", return_value="client") as mock_client:
        result = matcher.get_gemini_client(timeout_ms=12000)

    assert result == "client"
    mock_client.assert_called_once_with(api_key="AIzaTestKey", http_options={"timeout": 12000})


def test_form_resolver_wires_screening_answers_and_skips_missing():
    from src.ai.form_resolver import resolve_form_fields

    captured = {}
    mock_response = MagicMock()
    mock_response.text = '{"resolutions": []}'
    mock_client = MagicMock()

    def fake_generate_content(**kwargs):
        captured.update(kwargs)
        return mock_response

    mock_client.models.generate_content.side_effect = fake_generate_content
    fields = [{"field_id": "f1", "id": "salary", "label": "Expected Salary", "name": "salary", "tag": "input"}]
    profile = {
        "personal_info": {"name": "Max Mustermann"},
        "screening_answers": {
            "citizenship_status": "non_eu",
            "visa_sponsorship_required": True,
            "security_clearance_eligible": False,
            "expected_salary_eur": 60000,
            "notice_period": "2 weeks",
            "relocation_willingness": "country_only",
            "travel_readiness_pct": 15,
            "driving_license": "B",
            "default_source": "Company Website",
            "german_level": "B2",
            "english_level": "C1",
        },
    }

    with patch("src.ai.matcher.get_gemini_client", return_value=mock_client):
        result = resolve_form_fields(
            fields=fields,
            job_context={"company": "Acme", "position": "Dev"},
            candidate_profile=profile,
            candidate_name="Max Mustermann",
        )

    assert result["success"] is True
    prompt = captured["contents"]
    assert "Expected salary: 60000" in prompt
    assert "Visa sponsorship: required" in prompt
    assert "Security clearance eligible: no" in prompt
    assert "Relocation readiness: yes (within residence country only)" in prompt
    assert "Travel readiness: 15%" in prompt
    assert "Availability / Notice Period: 2 weeks" in prompt
    assert "Driver's License: B" in prompt
    assert 'Default application source ("How did you hear about us?"): Company Website' in prompt
    assert "German (B2)" in prompt
    assert "English (C1)" in prompt

