import httpx
import pytest

from app.ai.completions import GEMINI_BASE, complete
from app.config import settings


@pytest.mark.parametrize("base,expected", [(GEMINI_BASE, 3), ("https://example.org/v1", 1)])
def test_gemini_fallback_is_provider_bound(monkeypatch, base, expected):
    monkeypatch.setattr(settings, "llm_api_key", "one")
    monkeypatch.setattr(settings, "gemini_backup_keys", "one,two,three")
    calls = []

    def handle(req):
        calls.append(req.headers["authorization"])
        if len(calls) == 1:
            return httpx.Response(403, json={})
        if len(calls) == 2:
            return httpx.Response(429, json={})
        return httpx.Response(200, json={"ok": True})

    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        if expected == 1:
            with pytest.raises(httpx.HTTPStatusError):
                complete(client, base, "one", {"model": "test"})
        else:
            assert complete(client, base, "one", {"model": "gemini-helium"})["ok"]
    assert calls == ["Bearer one", "Bearer two", "Bearer three"][:expected]
