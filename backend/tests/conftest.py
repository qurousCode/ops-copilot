# conftest.py — shared pytest fixtures for ops-copilot backend tests.
# Individual test modules set their own environment variables before importing app code.

# Initialize the application's engine before legacy test modules mutate
# DATABASE_URL at import time. Stage 7 integration and rollback tests run
# against the migrated PostgreSQL database supplied by Docker Compose.
import os

# The test process must be deterministic even when launched through the
# production Compose service, whose runtime providers are real TrOCR/Nominatim.
# Set these before importing app modules because application settings are cached.
os.environ["OCR_PROVIDER"] = "mock"
os.environ["GEOCODER_PROVIDER"] = "mock"
os.environ["LLM_PROVIDER"] = "mock"

from app.main import app as _app  # noqa: F401
import pytest

from app.services.authentication import AuthIdentity, get_current_identity
from app.models.enums import UserRole


@pytest.fixture(autouse=True)
def dispatcher_identity_for_existing_api_tests():
    """Keep legacy domain suites focused on domain behavior; auth tests remove this override."""
    app = _app
    app.dependency_overrides[get_current_identity] = lambda: AuthIdentity(
        id="test-dispatcher",
        username="test-dispatcher",
        role=UserRole.DISPATCHER,
        rider_id=None,
        name="Test Dispatcher",
    )
    yield
    app.dependency_overrides.pop(get_current_identity, None)
