"""End-to-end API, SQLite persistence, shelf lifecycle, single-slot replace, and contextual chat tests."""

from pathlib import Path
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient

from app.config import settings
from app.main import app
from app.storage import LocalStore


def _make_client_with_tmp_db(tmp_path: Path) -> TestClient:
    app.state.store = LocalStore(db_path=tmp_path / "test.db")
    return TestClient(app)


def test_persistence_across_store_reopen_and_workspace_isolation(tmp_path: Path):
    db_file = tmp_path / "persist.db"
    app.state.store = LocalStore(db_path=db_file)
    client = TestClient(app)

    headers_a = {"X-Workspace-Id": "user-alpha"}
    headers_b = {"X-Workspace-Id": "user-beta"}

    # User A creates routine + adds shelf item + sends chat
    r = client.post(
        "/api/routine/generate",
        headers=headers_a,
        json={
            "domains": ["skincare"],
            "routine_complexity": "minimal",
            "currency": "KZT",
            "skin_type": "oily",
            "skincare_goals": ["oil_control"],
            "budget_usd": 50.0,
            "ai_mode": "local",
        },
    )
    assert r.status_code == 200
    client.post("/api/shelf", headers=headers_a, json={"product_id": "sk-cln-01", "status": "using"})
    client.post("/api/chat", headers=headers_a, json={"message": "Сделай дешевле"})

    # Simulate restart by instantiating a brand new LocalStore pointing to the same SQLite file
    app.state.store = LocalStore(db_path=db_file)
    ws_a = client.get("/api/workspace", headers=headers_a).json()
    ws_b = client.get("/api/workspace", headers=headers_b).json()

    assert ws_a["routine"] is not None
    assert ws_a["profile"]["skin_type"] == "oily"
    assert len(ws_a["shelf"]) == 1
    assert len(ws_a["chat"]) == 2

    # Workspace B is cleanly isolated
    assert ws_b["routine"] is None
    assert len(ws_b["shelf"]) == 0
    assert len(ws_b["chat"]) == 0


def test_bought_item_moves_to_shelf_and_single_slot_replace_preserves_other_slots(tmp_path: Path):
    client = _make_client_with_tmp_db(tmp_path)
    headers = {"X-Workspace-Id": "ws-shelf-replace"}

    gen = client.post(
        "/api/routine/generate",
        headers=headers,
        json={
            "domains": ["skincare", "haircare"],
            "routine_complexity": "minimal",
            "currency": "KZT",
            "skin_type": "combination",
            "hair_type": "wavy",
            "skincare_goals": ["hydration"],
            "haircare_goals": ["frizz_control"],
            "budget_usd": 80.0,
            "ai_mode": "local",
        },
    ).json()

    cleanser = next(s for s in gen["steps"] if s["slot"] == "cleanser")
    shampoo = next(s for s in gen["steps"] if s["slot"] == "shampoo")
    initial_spend = gen["total_new_spend_usd"]

    # 1. Mark recommended cleanser as "Купил / Уже есть"
    bought = client.post(
        "/api/shelf",
        headers=headers,
        json={"product_id": cleanser["product_id"], "status": "using", "in_active_routine": True},
    ).json()
    assert bought["item"]["status"] == "using"
    assert bought["routine"]["total_new_spend_usd"] < initial_spend
    owned_cln = next(s for s in bought["routine"]["steps"] if s["slot"] == "cleanser")
    assert owned_cln["status"] == "owned"
    assert owned_cln["effective_cost_usd"] == 0.0

    # 2. Replace ONLY shampoo with an alternative and verify other slots stayed identical
    alts = client.get(
        f"/api/routine/alternatives?slot=shampoo&current_product_id={shampoo['product_id']}",
        headers=headers,
    ).json()["alternatives"]
    assert len(alts) >= 1
    new_shampoo_id = alts[0]["product_id"]

    before_other_ids = {s["slot"]: s["product_id"] for s in bought["routine"]["steps"] if s["slot"] != "shampoo"}
    replaced = client.post(
        "/api/routine/replace-step",
        headers=headers,
        json={"slot": "shampoo", "new_product_id": new_shampoo_id, "pin_after_replace": True},
    ).json()
    after_other_ids = {s["slot"]: s["product_id"] for s in replaced["steps"] if s["slot"] != "shampoo"}
    assert after_other_ids == before_other_ids
    assert any(s["slot"] == "shampoo" and s["product_id"] == new_shampoo_id and s["is_pinned"] for s in replaced["steps"])


def test_chat_proposal_requires_apply_and_fragrance_intensity_swap(tmp_path: Path):
    client = _make_client_with_tmp_db(tmp_path)
    headers = {"X-Workspace-Id": "ws-chat-flow"}

    gen = client.post(
        "/api/routine/generate",
        headers=headers,
        json={
            "domains": ["skincare", "fragrance"],
            "routine_complexity": "standard",
            "currency": "KZT",
            "skin_type": "combination",
            "skincare_goals": ["hydration", "brightening"],
            "fragrance_families": ["woody", "fresh"],
            "fragrance_intensity": "strong",
            "fragrance_occasions": ["evening"],
            "budget_usd": 200.0,
            "ai_mode": "local",
        },
    ).json()
    initial_spend = gen["total_new_spend_usd"]

    # 1. Ask to make it cheaper -> returns pending proposal WITHOUT mutating routine yet
    chat_res = client.post("/api/chat", headers=headers, json={"message": "Сделай дешевле"}).json()
    msg = chat_res["assistant_message"]
    assert msg["proposal"] is not None
    assert msg["proposal_status"] == "pending"

    ws_before_apply = client.get("/api/workspace", headers=headers).json()
    assert ws_before_apply["routine"]["total_new_spend_usd"] == initial_spend

    # 2. Apply proposal -> routine spend actually drops
    applied = client.post(
        "/api/chat/apply",
        headers=headers,
        json={"message_id": msg["id"], "decision": "apply"},
    ).json()
    assert applied["message"]["proposal_status"] == "applied"
    assert applied["workspace"]["routine"]["total_new_spend_usd"] < initial_spend

    # 3. Ask for a less intense fragrance -> proposes lighter fragrance
    frag_chat = client.post(
        "/api/chat",
        headers=headers,
        json={"message": "Замени аромат на менее интенсивный"},
    ).json()["assistant_message"]
    assert frag_chat["proposal"] is not None
    assert any(a["action_type"] == "replace_slot" and a["slot"] == "fragrance" for a in frag_chat["proposal"]["actions"])


def test_chat_handles_llm_timeout_honestly_without_losing_dialogue(tmp_path: Path):
    client = _make_client_with_tmp_db(tmp_path)
    headers = {"X-Workspace-Id": "ws-llm-fail"}

    client.post(
        "/api/routine/generate",
        headers=headers,
        json={"domains": ["skincare"], "budget_usd": 60.0, "currency": "KZT", "ai_mode": "local"},
    )

    class _FailingClient:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def post(self, *args, **kwargs):
            raise httpx.TimeoutException("simulated timeout")

    with patch.object(settings, "llm_api_key", "dummy-test-key"), patch(
        "app.ai.assistant.httpx.Client", _FailingClient
    ):
        res = client.post("/api/chat", headers=headers, json={"message": "Сделай дешевле"}).json()
        assert res["assistant_message"]["ai_source"] == "llm_unavailable"
        assert "недоступна" in res["assistant_message"]["content"].lower()

    # Verify dialogue history was preserved
    chat_state = client.get("/api/chat", headers=headers).json()
    assert len(chat_state["messages"]) == 2
