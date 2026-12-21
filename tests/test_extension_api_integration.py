"""Tests for the Sarathi Browser Extension API backend integration."""

import uuid
from unittest.mock import MagicMock, patch
import pytest
from fastapi.testclient import TestClient
from src.dashboard.app import app
from src.dashboard.routers.auth import create_access_token
from src.db.database import create_user, get_db_connection, is_postgres


@pytest.fixture
def test_client():
    return TestClient(app)


@pytest.fixture
def extension_user_and_headers():
    unique_suffix = uuid.uuid4().hex[:8]
    email = f"extension_{unique_suffix}@example.com"
    u = create_user(email, "password123", "Extension Tester", tier="pro", is_verified=True)
    user_id = u["id"]

    token = create_access_token({
        "sub": f"user_{user_id}",
        "user_id": user_id,
        "id": user_id,
        "email": email,
        "role": "candidate",
    })
    return {"id": user_id, "email": email}, {"Authorization": f"Bearer {token}"}


def test_extension_application_lookup(test_client, extension_user_and_headers):
    # Lookup without parameters returns found: False for an authenticated user
    _user, headers = extension_user_and_headers
    resp = test_client.get("/api/applications/lookup", headers=headers)
    assert resp.status_code == 200
    data = resp.json()
    assert "found" in data


def test_extension_application_lookup_requires_auth(test_client):
    resp = test_client.get("/api/applications/lookup")
    assert resp.status_code == 401


@patch("src.dashboard.routers.seeds.append_slug_to_seed")
def test_extension_seed_discovery(mock_append, test_client, extension_user_and_headers):
    mock_append.return_value = True
    _user, headers = extension_user_and_headers
    payload = {
        "url": "https://careers.example.com/jobs/123",
        "ats_type": "greenhouse",
        "slug": f"test-company-{uuid.uuid4().hex[:6]}",
        "company": "Test Company",
        "source": "extension",
    }
    resp = test_client.post("/api/seeds/discover", json=payload, headers=headers)
    assert resp.status_code == 200
    data = resp.json()
    assert data["success"] is True


def test_extension_seed_discovery_requires_auth(test_client):
    payload = {
        "url": "https://careers.example.com/jobs/123",
        "ats_type": "greenhouse",
        "slug": "test-company-auth",
    }
    resp = test_client.post("/api/seeds/discover", json=payload)
    assert resp.status_code == 401


def test_extension_profile_and_custom_fields(test_client, extension_user_and_headers):
    user, headers = extension_user_and_headers

    # 1. Fetch profile
    resp_prof = test_client.get("/api/profile", headers=headers)
    assert resp_prof.status_code == 200
    pdata = resp_prof.json()
    assert "personal_info" in pdata

    # 2. Save learned custom fields
    save_payload = {
        "fields": {
            "notice_period_days": "30",
            "preferred_work_mode": "Hybrid",
        }
    }
    resp_save = test_client.post("/api/profile/custom-fields", json=save_payload, headers=headers)
    assert resp_save.status_code == 200

    # 3. Read back learned custom fields
    resp_get = test_client.get("/api/profile/custom-fields", headers=headers)
    assert resp_get.status_code == 200
    gdata = resp_get.json()
    assert "fields" in gdata
    assert gdata["fields"]["notice_period_days"] == "30"


@patch("src.ai.matcher.get_gemini_client")
def test_extension_copilot_endpoint(mock_client_fn, test_client, extension_user_and_headers):
    user, headers = extension_user_and_headers

    mock_client = MagicMock()
    mock_resp = MagicMock()
    mock_resp.text = "Ich habe umfassende praktische Erfahrung mit Python und Docker aus meiner Tätigkeit bei Bosch Engineering."
    mock_client.models.generate_content.return_value = mock_resp
    mock_client_fn.return_value = mock_client

    payload = {
        "question": "Welche Erfahrungen haben Sie mit Python?",
        "company": "Bosch",
        "language": "de",
    }
    resp = test_client.post("/api/answer-form-question", json=payload, headers=headers)
    assert resp.status_code == 200
    data = resp.json()
    assert data["success"] is True
    assert "Bosch Engineering" in data["answer"]


def test_extension_patch_application_status(test_client, extension_user_and_headers):
    user, headers = extension_user_and_headers
    # First create an application row for this test user
    create_payload = {
        "company": "Test Company Alpha",
        "position": "Software Engineer",
        "job_url": "https://example.com/job/123",
        "cv_pdf_path": "",
        "cover_pdf_path": "",
        "notes": "Testing",
    }
    resp_create = test_client.post("/api/applications", json=create_payload, headers=headers)
    assert resp_create.status_code == 200

    # Then patch its status to Applied
    patch_payload = {
        "company": "Test Company Alpha",
        "position": "Software Engineer",
        "job_url": "https://example.com/job/123",
        "status": "Applied",
    }
    resp = test_client.patch("/api/applications", json=patch_payload, headers=headers)
    assert resp.status_code == 200
    assert resp.json()["success"] is True


@patch("src.ai.form_resolver.resolve_form_fields")
def test_extension_ai_form_autofill_endpoint(mock_resolve, test_client, extension_user_and_headers):
    user, headers = extension_user_and_headers
    mock_resolve.return_value = {
        "success": True,
        "resolutions": [
            {
                "field_id": "ai_f_0",
                "semantic_intent": "first_name",
                "action": "set_value",
                "value": "Toyanath",
                "selected_option_index": None,
                "confidence": 1.0,
                "reasoning": "Candidate name"
            }
        ],
        "fields_count": 1,
        "resolved_count": 1,
        "error": None,
    }

    payload = {
        "url": "https://careers.example.com/job/456",
        "company": "Neural Frames",
        "position": "Backend Engineer",
        "fields": [
            {
                "field_id": "ai_f_0",
                "tag": "input",
                "type": "text",
                "label": "Vorname",
                "context": "Name",
                "options": [],
                "required": True
            }
        ]
    }
    resp = test_client.post("/api/ai-form-autofill", json=payload, headers=headers)
    assert resp.status_code == 200
    data = resp.json()
    assert data["success"] is True
    assert len(data["resolutions"]) == 1
    assert data["resolutions"][0]["value"] == "Toyanath"

