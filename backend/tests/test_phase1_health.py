"""
Phase 1 tests — scaffold and health endpoint.

These tests run in-process without a real database by monkeypatching
check_db_connection at the module level. They verify:
  1. /health returns 200 with correct shape
  2. /health body has all required keys
  3. Demo mode flag is surfaced
  4. Settings load correctly
"""
from __future__ import annotations

import os

# Set environment before importing app modules (settings are cached after first import)
os.environ["DATABASE_URL"] = "sqlite:///./test_phase1.db"
os.environ["DEMO_MODE"] = "true"

import pytest
from fastapi.testclient import TestClient


# ── /health ───────────────────────────────────────────────────────────────────

class TestHealthEndpoint:
    def setup_method(self):
        """Patch check_db_connection before each test."""
        import app.main as mod
        self._original = mod.check_db_connection
        mod.check_db_connection = lambda: "ok"
        from app.main import app
        self.client = TestClient(app)

    def teardown_method(self):
        import app.main as mod
        mod.check_db_connection = self._original

    def test_health_returns_200(self):
        response = self.client.get("/health")
        assert response.status_code == 200

    def test_health_body_has_required_keys(self):
        body = self.client.get("/health").json()
        for key in ("status", "database", "ocr", "llm", "demo_mode"):
            assert key in body, f"Missing key: {key}"

    def test_health_status_ok(self):
        body = self.client.get("/health").json()
        assert body["status"] == "ok"

    def test_health_database_ok(self):
        body = self.client.get("/health").json()
        assert body["database"] == "ok"

    def test_health_demo_mode_is_bool(self):
        body = self.client.get("/health").json()
        assert isinstance(body["demo_mode"], bool)

    def test_health_still_200_when_db_degraded(self):
        """HTTP 200 even when DB is unreachable — only body indicates failure."""
        import app.main as mod
        mod.check_db_connection = lambda: "error: connection refused"
        response = self.client.get("/health")
        assert response.status_code == 200
        body = response.json()
        assert "error" in body["database"]
        # Restore
        mod.check_db_connection = lambda: "ok"


# ── Settings ──────────────────────────────────────────────────────────────────

class TestSettings:
    def test_app_name_not_empty(self):
        from app.core.config import get_settings
        s = get_settings()
        assert s.APP_NAME

    def test_database_url_set(self):
        from app.core.config import get_settings
        s = get_settings()
        assert s.DATABASE_URL  # just needs to be non-empty

    def test_ocr_threshold_in_range(self):
        from app.core.config import get_settings
        s = get_settings()
        assert 0.0 <= s.OCR_CONFIDENCE_THRESHOLD <= 1.0

    def test_demo_mode_true(self):
        from app.core.config import get_settings
        s = get_settings()
        assert s.DEMO_MODE is True

    def test_only_mock_and_gemini_llm_providers_are_selectable(self):
        from pydantic import ValidationError
        from app.core.config import Settings
        assert Settings(LLM_PROVIDER="mock").LLM_PROVIDER == "mock"
        assert Settings(LLM_PROVIDER="gemini").LLM_PROVIDER == "gemini"
        with pytest.raises(ValidationError):
            Settings(LLM_PROVIDER="openai")
