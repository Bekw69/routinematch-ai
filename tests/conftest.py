"""Never send test profiles to a configured cloud account."""
import pytest

from app.config import settings


@pytest.fixture(autouse=True)
def offline_cloud_credentials(monkeypatch):
    monkeypatch.setattr(settings, "llm_api_key", "")
    monkeypatch.setattr(settings, "gemini_backup_keys", "")
