"""End-to-end tests for personal accounts (register/login/logout/3 profile modes),
bath tools catalog (мочалки/щётки), and conversational AI routine builder & gap advisor."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.catalog import get_catalog
from app.main import app
from app.models import OwnedProductInput, STORE_NAMES
from app.storage import LocalStore


def _make_client(tmp_path: Path) -> TestClient:
    store = LocalStore(db_path=tmp_path / "auth_test.db")
    app.state.store = store
    return TestClient(app)


def test_personal_account_register_login_logout_isolation_and_gender_modes(tmp_path: Path):
    client = _make_client(tmp_path)

    # 1. Register male account
    reg1 = client.post(
        "/api/auth/register",
        json={
            "login": "Beknazar_Test@mail.kz",
            "password": "securepassword123",
            "display_name": "Бекназар",
            "gender_profile": "male",
        },
    )
    assert reg1.status_code == 200
    d1 = reg1.json()
    token1 = d1["token"]
    assert d1["user"]["login"] == "beknazar_test@mail.kz"
    assert d1["user"]["gender_profile"] == "male"
    assert d1["user"]["gender_profile_label"] == "Мужской"
    assert d1["workspace"]["account"]["id"] == d1["user"]["id"]

    # 2. Duplicate login rejected (409)
    dup = client.post(
        "/api/auth/register",
        json={
            "login": "beknazar_test@mail.kz",
            "password": "anotherpassword",
            "display_name": "Другой",
            "gender_profile": "individual",
        },
    )
    assert dup.status_code == 409

    # 3. Register second account with "individual" mode
    reg2 = client.post(
        "/api/auth/register",
        json={
            "login": "user_individual",
            "password": "mypassword99",
            "display_name": "Алиса",
            "gender_profile": "individual",
        },
    )
    assert reg2.status_code == 200
    d2 = reg2.json()
    token2 = d2["token"]
    assert d2["user"]["gender_profile"] == "individual"
    assert d2["user"]["gender_profile_label"] == "Все средства"

    # 4. Add shelf item under account 1 -> must NOT leak into account 2
    sh1 = client.post(
        "/api/shelf",
        headers={"Authorization": f"Bearer {token1}"},
        json={"product_id": "bd-tl-02", "status": "using"},
    )
    assert sh1.status_code == 200

    ws1 = client.get("/api/workspace", headers={"Authorization": f"Bearer {token1}"}).json()
    ws2 = client.get("/api/workspace", headers={"Authorization": f"Bearer {token2}"}).json()
    assert len(ws1["shelf"]) == 1
    assert ws1["shelf"][0]["product_id"] == "bd-tl-02"
    assert len(ws2["shelf"]) == 0

    # 5. Switch profile mode on account 2 to female
    sw = client.patch(
        "/api/auth/profile-mode",
        headers={"Authorization": f"Bearer {token2}"},
        json={"gender_profile": "female"},
    )
    assert sw.status_code == 200
    assert sw.json()["user"]["gender_profile"] == "female"
    assert sw.json()["user"]["gender_profile_label"] == "Женский"

    # 6. Wrong password rejected (401), logout invalidates token, re-login restores shelf
    bad_login = client.post(
        "/api/auth/login",
        json={"login": "beknazar_test@mail.kz", "password": "wrongpassword"},
    )
    assert bad_login.status_code == 401

    lo = client.post("/api/auth/logout", headers={"Authorization": f"Bearer {token1}"})
    assert lo.status_code == 200
    me_after = client.get("/api/auth/me", headers={"Authorization": f"Bearer {token1}"}).json()
    assert me_after["authenticated"] is False

    relogin = client.post(
        "/api/auth/login",
        json={"login": "beknazar_test@mail.kz", "password": "securepassword123"},
    )
    assert relogin.status_code == 200
    new_token1 = relogin.json()["token"]
    assert len(relogin.json()["workspace"]["shelf"]) == 1
    assert relogin.json()["workspace"]["shelf"][0]["product_id"] == "bd-tl-02"

    me_ok = client.get("/api/auth/me", headers={"Authorization": f"Bearer {new_token1}"}).json()
    assert me_ok["authenticated"] is True
    assert me_ok["user"]["login"] == "beknazar_test@mail.kz"


def test_bath_tools_catalog_and_safe_recognition():
    catalog = get_catalog()
    bath_items = [p for p in catalog.products if p.category == "bath_tools"]
    assert len(bath_items) >= 5
    for item in bath_items:
        assert item.domain == "bodycare"
        assert item.product_url and item.product_url.startswith("https://")
        assert item.store_name in STORE_NAMES.values()

    # Custom unknown sponge/loofah must suggest bath_tools without auto-guessing ingredients
    res = catalog.inspect_owned_input(OwnedProductInput(custom_name="Моя мягкая мочалка для душа XYZ"))
    assert res.status == "needs_confirmation"
    assert res.suggested_domain == "bodycare"
    assert res.suggested_category == "bath_tools"
    assert res.ingredients_known is False


def test_chat_builds_routine_from_user_data_and_advises_on_gaps(tmp_path: Path):
    client = _make_client(tmp_path)

    reg = client.post(
        "/api/auth/register",
        json={
            "login": "chat_builder_user",
            "password": "password123",
            "display_name": "Даулет",
            "gender_profile": "male",
        },
    ).json()
    headers = {"Authorization": f"Bearer {reg['token']}"}

    # Test deterministic grounded path without external LLM call
    with patch("app.config.Settings.resolve_chat_llm", return_value={"configured": False, "provider": "none", "base_url": "", "api_key": "", "model": None}):
        # 1. Brand-new user (no wizard filled yet!) gives data & budget directly in AI chat
        chat1 = client.post(
            "/api/chat",
            headers=headers,
            json={
                "message": "Подбери базовый уход: жирная кожа и прыщи, нужен уход за лицом, телом, мочалка и крем для рук на 30 000 ₸"
            },
        )
        assert chat1.status_code == 200
        assistant_msg = chat1.json()["assistant_message"]
        proposal = assistant_msg["proposal"]
        assert proposal is not None
        assert any(a["action_type"] == "build_routine" for a in proposal["actions"])

        # Apply-before-mutate invariant: workspace still has NO routine until user clicks Применить
        ws_before = client.get("/api/workspace", headers=headers).json()
        assert ws_before["routine"] is None

        # 2. User clicks Применить -> routine is saved strictly within budget (30,000 KZT = $60)
        applied = client.post(
            "/api/chat/apply",
            headers=headers,
            json={"message_id": assistant_msg["id"], "decision": "apply"},
        )
        assert applied.status_code == 200
        ws_after = applied.json()["workspace"]
        assert ws_after["routine"] is not None
        assert ws_after["routine"]["total_new_spend_usd"] <= ws_after["routine"]["budget_usd"] + 1e-6
        slots = {s["slot"] for s in ws_after["routine"]["steps"]}
        assert "cleanser" in slots
        assert "bath_tools" in slots
        assert "hand_cream" in slots

        # All recommended items must be grounded in catalog
        catalog = get_catalog()
        for step in ws_after["routine"]["steps"]:
            if step["status"] == "recommended":
                assert step["product_id"] in catalog.by_id

        # 3. Ask what is missing & request care advice
        chat2 = client.post(
            "/api/chat",
            headers=headers,
            json={"message": "Чего не хватает в моей рутине? Дай советы по уходу"},
        )
        assert chat2.status_code == 200
        advice_msg = chat2.json()["assistant_message"]
        assert "рутин" in advice_msg["content"].lower() or "совет" in advice_msg["content"].lower()


def test_change_password_revokes_sessions_and_protects_private_workspace(tmp_path):
    from secrets import token_urlsafe

    client = _make_client(tmp_path)
    credentials = {"login": "private_test", "password": token_urlsafe()}
    account = client.post("/api/auth/register", json=credentials).json()
    other = client.post("/api/auth/login", json=credentials).json()
    headers = {"Authorization": "Bearer " + account["token"]}
    spoof = {"X-Workspace-Id": account["user"]["workspace_id"]}
    assert client.get("/api/workspace", headers=spoof).status_code == 401
    change = {"current_password": token_urlsafe(), "new_password": token_urlsafe()}
    assert client.post("/api/auth/password", headers=headers, json=change).status_code == 400
    change["current_password"] = credentials["password"]
    assert client.post("/api/auth/password", headers=headers, json=change).status_code == 200
    for session in (account, other):
        expired = {"Authorization": "Bearer " + session["token"]}
        assert client.get("/api/workspace", headers=expired).status_code == 401
    assert client.post("/api/auth/login", json=credentials).status_code == 401
    credentials["password"] = change["new_password"]
    assert client.post("/api/auth/login", json=credentials).json()["user"] == account["user"]


def test_direct_catalog_filter_before_pagination(tmp_path):
    client = _make_client(tmp_path)
    items = client.get("/api/catalog").json()["products"]
    direct = [p for p in items if p["link_type"] == "direct_product"]
    page = client.get("/api/catalog?direct_only=true&limit=3").json()
    assert 3 < page["total_count"] == len(direct) < len(items)
    assert page["products"] == direct[:3]


def test_chat_budget_distinguishes_age_spf_and_small_limits():
    from app.ai.assistant import _extract_budget_from_text as parse, _extract_profile_patch_from_text

    assert parse("Мне 22 года, SPF 50, бюджет 17 500 ₸", "KZT") == 35
    assert parse("Мне 22 года, SPF 50", "USD") is None
    assert parse("мне 20 лет, бюджет 30к", "KZT") == 60
    assert parse("SPF 30 до $19.50", "USD") == 19.5
    assert parse("снизь на 25%", "USD") is None
    for amount in (0, 500, 1500):
        patch, _ = _extract_profile_patch_from_text(f"подбери на {amount} ₸", None, "KZT")
        assert patch["budget_usd"] == amount / 500


def test_registration_moves_guest_data_once(tmp_path):
    from secrets import token_urlsafe
    client = _make_client(tmp_path)
    guest = {"X-Workspace-Id": "ws-guest-transfer"}
    client.post("/api/routine/generate", headers=guest, json={"budget_usd": 30, "ai_mode": "local"})
    app.state.store.add_chat_message("ws-guest-transfer", role="user", content="hello", ai_source="user")
    response = client.post("/api/auth/register", headers=guest,
                           json={"login": "migrate_guest", "password": token_urlsafe()}).json()
    assert response["workspace"]["routine"]["budget_usd"] == 30
    assert response["workspace"]["chat"][0]["content"] == "hello"
    assert client.get("/api/workspace", headers=guest).json()["routine"] is None
    photos = [bool(p["image_url"]) for p in client.get("/api/catalog").json()["products"]]
    assert photos == sorted(photos, reverse=True)


def test_workspace_requires_identity_and_login_is_throttled(tmp_path):
    client = _make_client(tmp_path)
    assert client.get("/api/workspace").status_code == 400
    assert client.get("/api/workspace", headers={"X-Workspace-Id": "default"}).status_code == 400
    assert client.get("/api/workspace", headers={"X-Workspace-Id": "acct-other"}).status_code == 401
    payload = {"login": "rate-limit-test", "password": "wrong-password"}
    with patch("app.main.monotonic", return_value=100):
        for _ in range(5):
            assert client.post("/api/auth/login", json=payload).status_code == 401
        assert client.post("/api/auth/login", json=payload).status_code == 429
    with patch("app.main.monotonic", return_value=161):
        assert client.post("/api/auth/login", json=payload).status_code == 401
