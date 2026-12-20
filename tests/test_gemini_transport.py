import json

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


def test_chat_still_answers_when_every_key_is_out_of_quota(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from app.main import app
    from app.storage import LocalStore

    monkeypatch.setattr(app.state, "store", LocalStore(tmp_path / "quota.db"), raising=False)
    monkeypatch.setattr("app.config.Settings.resolve_chat_llm", lambda self, *a, **k: {
        "configured": True, "provider": "cloud", "base_url": GEMINI_BASE, "api_key": "one", "model": "gemini-helium", "timeout": 5})

    def refuse(client, *args, **kwargs):
        request = httpx.Request("POST", GEMINI_BASE)
        raise httpx.HTTPStatusError("quota", request=request, response=httpx.Response(429, request=request))

    monkeypatch.setattr("app.ai.assistant.complete", refuse)
    client = TestClient(app, headers={"X-Workspace-Id": "guest-quota"})
    client.post("/api/routine/generate", json={"domains": ["skincare"], "budget_usd": 60, "currency": "KZT"})
    last = json.loads(client.post("/api/chat/stream", json={"message": "Сделай дешевле"}).text.splitlines()[-1])
    message = last["done"]["assistant_message"]
    assert message["ai_source"] == "llm_unavailable"
    assert message["proposal"]["actions"][0]["action_type"] == "update_budget"
