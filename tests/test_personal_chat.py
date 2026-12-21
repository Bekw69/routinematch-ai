import json

import pytest
from fastapi.testclient import TestClient

from app.ai.assistant import RoutineAssistant
from app.ai.personal import options, profile_tool
from app.main import app, metadata
from app.storage import LocalStore


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(app.state, "store", LocalStore(tmp_path / "personal.db"), raising=False)
    return TestClient(app, headers={"X-Workspace-Id": "guest-personal"})


def ask(client, text, stream=False):
    path = "/api/chat/stream" if stream else "/api/chat"
    r = client.post(path, json={"message": text})
    assert r.status_code == 200
    result = json.loads(r.text.splitlines()[-1])["done"] if stream else r.json()
    return result["assistant_message"]


def decide(client, m, decision="apply"):
    r = client.post("/api/chat/apply", json={"message_id": m["id"], "decision": decision})
    assert r.status_code == 200
    return r.json()["workspace"]


def test_account_confirmation_and_relogin(client):
    creds = {"login": "testpersonal", "password": "test-pass-1"}
    account = client.post("/api/auth/register", json={**creds, "display_name": "Тест"}).json()
    client.headers["Authorization"] = "Bearer " + account["token"]
    m = ask(client, "Меня зовут Бекназар, у меня жирная кожа, люблю ванильные ароматы, бюджет 80 000 тенге. "
                    "Подбери мне уход и добавь его на полку.", True)
    before = client.get("/api/workspace").json()
    assert before["display_name"] == "Тест" and not before["shelf"] and not before["memories"]
    w = decide(client, m)
    assert w["account"]["display_name"] == w["profile"]["display_name"] == "Бекназар"
    assert w["profile"]["skin_type"] == "oily" and w["profile"]["budget_usd"] == 160
    assert w["shelf"] and w["routine"]["total_new_spend_usd"] <= 160
    assert w["memories"][0]["text"] == "ванильные ароматы"
    assert decide(client, m)["shelf"] == w["shelf"]
    client.post("/api/auth/logout")
    client.headers["Authorization"] = "Bearer " + client.post("/api/auth/login", json=creds,
                                                               headers={"Authorization": ""}).json()["token"]
    assert "Бекназар" in ask(client, "Что ты помнишь обо мне?")["content"]


def test_reject_is_final_and_scoped(client):
    m = ask(client, "Смени имя на Дана")
    other = {"X-Workspace-Id": "other-personal"}
    assert client.post("/api/chat/apply", headers=other,
                       json={"message_id": m["id"], "decision": "apply"}).status_code == 404
    decide(client, m, "reject")
    assert not decide(client, m)["display_name"]
    assert ask(client, "Открой полку")["proposal"]["actions"][0]["slot"] == "shelf"


def test_saved_product_references_and_clear(client):
    m = ask(client, "Посоветуй духи с ванилью", True)
    second = m["product_ids"][1]
    assert len(m["product_ids"]) >= 2
    for _ in range(42):
        app.state.store.add_chat_message("guest-personal", "assistant", "Совет")
    saved = decide(client, ask(client, "Добавь второй в избранное", True))
    assert saved["shelf"][0]["product_id"] == second
    assert saved["shelf"][0]["status"] == "wishlist"
    w = decide(client, ask(client, "Добавь его на полку"))
    assert len(w["shelf"]) == 1 and w["shelf"][0]["status"] == "using"
    cheaper = ask(client, "Помнишь тот парфюм? Найди похожий, но дешевле")
    assert cheaper["product_ids"] and second not in cheaper["product_ids"]
    client.delete("/api/chat")
    assert not ask(client, "Добавь второй в избранное")["proposal"]


def test_context_window_and_redaction():
    history = [{"role": "user", "content": str(i) + "x" * 400} for i in range(45)]
    messages = RoutineAssistant.chat_messages("now", history, None, None, [], None)
    assert len(messages) == 42 and messages[1]["content"] == history[5]["content"]
    history += [{"role": "user", "content": "private"}, {"role": "assistant", "content": "private",
                 "proposal_status": "rejected"}, {"role": "assistant", "content": "private", "ai_source": "account_summary"}]
    assert "private" not in str(RoutineAssistant.chat_messages("now", history, None, None, [], None))


def test_profile_tool_allowlist(monkeypatch):
    cfg = dict(provider="cloud", model="mock", api_key="dummy", base_url="https://example.invalid")
    args = {"skin_type": "dry", "hair_type": "straight"}

    def fake(*unused):
        fn = dict(name="edit_questionnaire", arguments=json.dumps(args))
        return {"choices": [{"message": {"tool_calls": [{"function": fn}]}}]}

    monkeypatch.setattr("app.ai.personal.complete", fake)
    assert profile_tool("Обнови анкету", options(metadata()), cfg) == args
    args["workspace_id"] = "other"
    assert not profile_tool("Обнови анкету", options(metadata()), cfg)


def test_safety_and_atomic_apply(client):
    m = ask(client, "Добавь Yves Saint Laurent Libre Eau de Parfum в избранное")
    assert m["proposal"]
    app.state.store.add_memory("guest-personal", "allergy", "ваниль")
    r = client.post("/api/chat/apply", json={"message_id": m["id"], "decision": "apply"})
    assert r.status_code == 409
    assert not client.get("/api/workspace").json()["shelf"]


def test_offline_edit_and_immediate_followup(client):
    w = decide(client, ask(client, "Измени тип кожи на сухую в анкете"))
    assert w["profile"]["skin_type"] == "dry"
    w = decide(client, ask(client, "Измени имя профиля на Анна"))
    assert w["display_name"] == "Анна"
    ask(client, "Подбери духи с ванилью")
    assert "Дешевле, чем" in ask(client, "А подешевле?")["content"]
