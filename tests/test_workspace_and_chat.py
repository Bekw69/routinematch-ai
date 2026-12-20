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

    with patch.object(settings, "ollama_enabled", False):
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
    with patch.object(settings, "ollama_enabled", False):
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
    with patch.object(settings, "ollama_enabled", False):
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


def test_gender_grooming_makeup_remover_foot_care_and_unisex_preserved(tmp_path: Path):
    client = _make_client_with_tmp_db(tmp_path)

    # 1. Male profile with shaving + beard + heat protection STILL receives unisex skincare/haircare products
    r_male = client.post(
        "/api/routine/generate",
        json={
            "gender": "male",
            "domains": ["skincare", "grooming", "haircare"],
            "routine_complexity": "standard",
            "skin_type": "sensitive",
            "hair_type": "straight",
            "haircare_goals": ["heat_protection", "hair_styling"],
            "shaving_habit": "face",
            "has_beard": "beard",
            "grooming_goals": ["shaving_comfort", "aftershave_soothing", "beard_softening"],
            "budget_usd": 140.0,
            "currency": "KZT",
            "ai_mode": "local",
        },
    )
    assert r_male.status_code == 200
    data_m = r_male.json()
    slots_m = {s["slot"] for s in data_m["steps"]}
    assert {"cleanser", "moisturizer", "sunscreen", "shaving_prep", "aftershave", "beard_care", "heat_protectant", "hair_styling"}.issubset(slots_m)
    # Unisex products are NOT excluded
    assert any(s["gender_focus"] == "unisex" for s in data_m["steps"])
    # Product card metadata populated
    for st in data_m["steps"]:
        assert st["variant_label"]
        assert st["store_name"]
        assert st["product_url"] and st["product_url"].startswith("https://")
    assert len(data_m["schedule"]["grooming"]) >= 2

    # 2. Unspecified gender + uses_makeup="daily" + foot_care -> activates makeup_remover & foot_care
    r_unspec = client.post(
        "/api/routine/generate",
        json={
            "gender": "unspecified",
            "domains": ["skincare", "hands_lips"],
            "routine_complexity": "minimal",
            "skin_type": "combination",
            "uses_makeup": "daily",
            "hands_lips_goals": ["lip_hydration", "hand_hydration", "foot_care"],
            "budget_usd": 100.0,
            "currency": "KZT",
            "ai_mode": "local",
        },
    )
    assert r_unspec.status_code == 200
    data_u = r_unspec.json()
    slots_u = {s["slot"] for s in data_u["steps"]}
    assert "makeup_remover" in slots_u
    assert "foot_care" in slots_u
    # Makeup remover appears first in PM schedule, not AM
    assert data_u["schedule"]["pm"][0]["slot"] == "makeup_remover"
    assert all(it["slot"] != "makeup_remover" for it in data_u["schedule"]["am"])


def test_catalog_filters_brands_price_and_pagination(tmp_path: Path):
    client = _make_client_with_tmp_db(tmp_path)

    page1 = client.get("/api/catalog?limit=12&offset=0&currency=KZT").json()
    assert page1["count"] == 12
    assert page1["total_count"] >= 130
    assert page1["has_more"] is True
    assert len(page1["brands"]) >= 40

    page2 = client.get("/api/catalog?limit=12&offset=12&currency=KZT").json()
    assert page2["count"] == 12
    assert {p["id"] for p in page1["products"]}.isdisjoint({p["id"] for p in page2["products"]})

    # Filter by category + brand + max_price_display in KZT
    groom = client.get("/api/catalog?domain=grooming&brand=Proraso&max_price_display=10000&currency=KZT").json()
    assert groom["total_count"] >= 2
    assert all(p["domain"] == "grooming" and p["brand"] == "Proraso" and p["price_usd"] <= 20.0 for p in groom["products"])


def test_profile_identity_name_and_avatar_crud_and_persistence(tmp_path: Path):
    db_file = tmp_path / "identity.db"
    app.state.store = LocalStore(db_path=db_file)
    client = TestClient(app)
    headers = {"X-Workspace-Id": "ws-identity"}

    # Tiny valid 1x1 JPEG data URL
    tiny_jpg = "data:image/jpeg;base64,/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAAgGBgcGBQgHBwcJCQgKDBQNDAsLDBkSEw8UHRofHh0aHBwgJC4nICIsIxwcKDcpLDAxNDQ0Hyc5PTgyPC4zNDL/wAALCAABAAEBAREA/8QAFAABAAAAAAAAAAAAAAAAAAAACf/EABQQAQAAAAAAAAAAAAAAAAAAAAD/2gAIAQEAAD8AVN//2Q=="

    # Save name + avatar
    r1 = client.put("/api/workspace/identity", headers=headers, json={"display_name": "Алина", "avatar_data_url": tiny_jpg})
    assert r1.status_code == 200
    assert r1.json()["display_name"] == "Алина"
    assert r1.json()["avatar_data_url"] == tiny_jpg

    # Reopen store & confirm persistence
    app.state.store = LocalStore(db_path=db_file)
    ws = client.get("/api/workspace", headers=headers).json()
    assert ws["display_name"] == "Алина"
    assert ws["avatar_data_url"] == tiny_jpg

    # Remove avatar keeps name intact
    r2 = client.put("/api/workspace/identity", headers=headers, json={"remove_avatar": True})
    assert r2.status_code == 200
    assert r2.json()["display_name"] == "Алина"
    assert r2.json()["avatar_data_url"] is None

    # Invalid avatar prefix rejected
    r_bad = client.put("/api/workspace/identity", headers=headers, json={"avatar_data_url": "javascript:alert(1)"})
    assert r_bad.status_code == 422


def test_chat_percentage_reduction_and_ollama_provider_path(tmp_path: Path):
    client = _make_client_with_tmp_db(tmp_path)
    headers = {"X-Workspace-Id": "ws-ollama-mock"}

    original = client.post(
        "/api/routine/generate",
        headers=headers,
        json={"domains": ["skincare", "haircare"], "budget_usd": 80.0, "currency": "KZT", "ai_mode": "local"},
    )

    class _MockOllamaResp:
        def raise_for_status(self):
            return None

        def json(self):
            return {
                "choices": [
                    {
                        "message": {
                            "content": "Подготовил более доступный вариант на 25% дешевле — нажмите «Применить», чтобы обновить набор."
                        }
                    }
                ]
            }

    class _MockClient:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def post(self, *args, **kwargs):
            return _MockOllamaResp()

    with patch.object(settings, "llm_api_key", ""), patch(
        "app.config.Settings.detect_ollama_model", return_value="qwen2.5:3b"
    ), patch("app.ai.assistant.httpx.Client", _MockClient):
        res = client.post("/api/chat", headers=headers, json={"message": "Сделай набор дешевле на 25%"}).json()
        msg = res["assistant_message"]
        assert msg["ai_source"] == "llm_ollama"
        assert res["llm_provider"] == "ollama"
        assert res["llm_model"] == "qwen2.5:3b"
        assert msg["proposal"] is not None
        # The discount applies to actual spend, which varies as the catalog grows.
        original.raise_for_status()
        spend = original.json()["total_new_spend_usd"]
        assert spend > 0
        budget_action = next(a for a in msg["proposal"]["actions"] if a["action_type"] == "update_budget")
        assert budget_action["new_budget_usd"] == round(spend * 0.75, 1)


def test_stream_local_final_pair(tmp_path):
    client = _make_client_with_tmp_db(tmp_path)
    with patch.object(settings, "ollama_enabled", False), patch.object(settings, "llm_api_key", ""):
        result = client.post("/api/chat/stream", headers={"X-Workspace-Id": "stream-test"},
                             json={"message": "Собери набор на 30000 тенге"}).json()["done"]
        assert result["assistant_message"]["proposal"]
        assert result["user_message"]["role"] == "user"


def test_fractional_budget_never_rounds_up(tmp_path):
    client = _make_client_with_tmp_db(tmp_path)
    for amount in (0, 0.53, 3, 39.8, 44.9, 60, 2000):
        response = client.post("/api/routine/generate", json={"budget_usd": amount, "ai_mode": "local"})
        assert response.status_code == 200
        assert response.json()["total_new_spend_usd"] <= amount
