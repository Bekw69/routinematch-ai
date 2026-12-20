"""Who can read what: accounts, guests, the public page, deleted photos and uploads."""

import base64
import io
import json
import os
import re
import uuid
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.ai.assistant import RoutineAssistant
from app.config import Settings
from app.main import app
from app.storage import LocalStore

client = TestClient(app)
DAY = datetime.now(timezone.utc).date().isoformat()
PUBLIC = {"/api/health", "/api/metadata", "/api/catalog", "/api/shared/{token}", "/api/owned/resolve",
          "/api/auth/register", "/api/auth/login", "/api/auth/logout", "/api/auth/me"}
STATELESS = {"/api/routine/generate", "/api/routine/rebalance"}  # count a plan from the request and store nothing
NO_LLM = {"configured": False, "provider": "none", "base_url": "", "api_key": "", "model": None}


@pytest.fixture(autouse=True)
def database(tmp_path, monkeypatch):
    had, previous = hasattr(app.state, "store"), getattr(app.state, "store", None)
    path = tmp_path / "privacy_test.db"
    app.state.store = LocalStore(db_path=path)
    monkeypatch.setattr(Settings, "resolve_chat_llm", lambda self, force_probe=False: dict(NO_LLM))
    yield path
    if had:
        app.state.store = previous
    else:
        del app.state.store


def picture(size=200, kind="JPEG") -> str:
    out = io.BytesIO()
    Image.frombytes("RGB", (size, size), os.urandom(size * size * 3)).save(out, kind)
    return f"data:image/{kind.lower()};base64,{base64.b64encode(out.getvalue()).decode()}"


def register():
    login = f"u{uuid.uuid4().hex[:8]}"
    answer = client.post("/api/auth/register", json={"login": login, "password": "test-pass-1", "display_name": "Тест"}).json()
    return {"Authorization": f"Bearer {answer['token']}"}, login


def fill(headers):
    """One secret of every kind. Returns the ids and the marks that must not leak."""
    def post(path, body):
        response = client.post(path, json=body, headers=headers)
        assert response.status_code == 200, (path, response.text)
        return response.json()

    photo = picture()
    item = post("/api/shelf", {"name": "Видимый крем", "category": "moisturizer", "domain": "skincare", "status": "using",
                               "notes": "ТАЙНА-полка", "price_usd": 43.21, "opened_date": DAY})["item"]
    entry = post("/api/diary", {"day": DAY, "tags": ["redness"], "note": "ТАЙНА-дневник", "photo": photo, "thumb": picture(40)})["entries"][0]
    memory = post("/api/memories", {"kind": "allergy", "text": "ТАЙНА-аллергия"})["memories"][0]
    post("/api/prices", {"shelf_item_id": item["id"], "store": "ТАЙНА-магазин", "price_usd": 5, "seen_on": DAY})
    price = client.get("/api/prices", params={"shelf_item_id": item["id"]}, headers=headers).json()["rows"][0]["id"]
    purchase = post("/api/purchases", {"shelf_item_id": item["id"], "price_usd": 43.21, "purchased_on": DAY})["purchase"]
    post("/api/routine/generate", {"budget_usd": 77.77, "domains": ["skincare"], "avoidances": ["pregnancy_unsafe"],
                                   "concerns_text": "ТАЙНА-пожелания"})
    message = post("/api/chat", {"message": "Сделай дешевле"})["assistant_message"]
    return {"item": item["id"], "entry": entry["id"], "memory": memory["id"], "price": price, "purchase": purchase["id"],
            "message": message["id"], "photo": photo}


# --- Accounts and guests ---

def test_every_private_route_needs_an_owner():
    """A new route without a check fails here, so it cannot be forgotten."""
    seen = 0
    for route in app.routes:
        path, methods = getattr(route, "path", ""), getattr(route, "methods", None) or set()
        if not path.startswith("/api/") or path in PUBLIC:
            continue
        for method in methods - {"HEAD", "OPTIONS"}:
            url = re.sub(r"\{\w+\}", "x", path)
            for headers in ({}, {"X-Workspace-Id": "default"}, {"X-Workspace-Id": "acct-usr-1"}, {"Authorization": "Bearer rm_wrong"}):
                answer = client.request(method, url, headers=headers, params={"day": DAY, "slot": "cleanser"}, json=None if method in ("GET", "DELETE") else {})
                if path in STATELESS and not headers:
                    continue
                assert answer.status_code in (400, 401, 422), (method, path, headers, answer.status_code)
                seen += 1
    assert seen > 100
    with app.state.store._connect() as conn:
        assert conn.execute("SELECT count(*) FROM workspaces").fetchone()[0] == 0, "nothing was created for strangers"


def test_one_account_cannot_read_or_change_another():
    owner, _ = register()
    ids = fill(owner)
    stranger, _ = register()
    before = client.get("/api/workspace", headers=owner).json()
    owner_space = before["workspace_id"]
    attempts = [
        ("GET", f"/api/diary/{ids['entry']}/photo", None), ("DELETE", f"/api/diary/{ids['entry']}", None),
        ("PATCH", f"/api/shelf/{ids['item']}", {"name": "взлом"}), ("DELETE", f"/api/shelf/{ids['item']}", None),
        ("DELETE", f"/api/purchases/{ids['purchase']}", None), ("DELETE", f"/api/prices/{ids['price']}", None),
        ("DELETE", f"/api/memories/{ids['memory']}", None), ("GET", f"/api/prices?shelf_item_id={ids['item']}", None),
        ("GET", f"/api/analogs?shelf_item_id={ids['item']}", None),
        ("POST", "/api/composition", {"text": "Aqua, Glycerin", "shelf_item_id": ids["item"]}),
        ("POST", "/api/chat/apply", {"message_id": ids["message"], "decision": "apply"}),
        ("POST", "/api/purchases", {"shelf_item_id": ids["item"], "price_usd": 1, "purchased_on": DAY}),
        ("PUT", "/api/today/marks", {"day": DAY, "period": "am", "item_id": ids["item"], "done": True}),
    ]
    guest = {"X-Workspace-Id": f"ws-{uuid.uuid4()}"}
    for method, url, body in attempts:
        for headers in (stranger, {**stranger, "X-Workspace-Id": owner_space}, guest):
            assert client.request(method, url, json=body, headers=headers).status_code == 404, (method, url)
    for path in ("/api/workspace", "/api/diary", "/api/chat", f"/api/today?day={DAY}", "/api/shelf"):
        text = client.get(path, headers={**stranger, "X-Workspace-Id": owner_space}).text
        assert "ТАЙНА" not in text and ids["item"] not in text, path
    assert client.get("/api/workspace", headers={"X-Workspace-Id": owner_space}).status_code == 401
    assert client.get("/api/workspace", headers=owner).json() == before


def test_logout_and_expiry_close_the_session(database):
    owner, _ = register()
    assert client.get("/api/diary", headers=owner).status_code == 200
    with app.state.store._connect() as conn:
        assert owner["Authorization"].split()[1] not in str([tuple(r) for r in conn.execute("SELECT * FROM sessions")]), "only a hash is stored"
        conn.execute("UPDATE sessions SET expires_at = '2020-01-01T00:00:00+00:00'")
    assert client.get("/api/diary", headers=owner).status_code == 401
    other, _ = register()
    client.post("/api/auth/logout", headers=other)
    assert client.get("/api/diary", headers=other).status_code == 401


# --- The public page ---

def test_public_page_never_shows_the_diary_or_other_private_data():
    owner, login = register()
    ids = fill(owner)
    share = {"show_shelf": True, "show_plan": True, "show_about": True}
    token = client.put("/api/workspace/share", json=share, headers=owner).json()["token"]
    answer = client.get(f"/api/shared/{token}")
    public = answer.json()
    assert public["shelf"][0]["name"] == "Видимый крем" and public["plan"]
    for secret in ("ТАЙНА", ids["photo"][40:200], *[v for k, v in ids.items() if k != "photo"], login, "acct-", "43.21", "77.77", "pregnancy", "redness", "diary", "photo"):
        assert secret not in json.dumps(public, ensure_ascii=False), secret
        assert secret not in answer.text
    assert set(public) == {"display_name", "avatar_data_url", "bio", "shelf", "plan", "about"}
    assert set(public["about"]) == {"skin_type", "hair_type"}
    assert "ТАЙНА" not in client.get(f"/u/{token}").text
    assert answer.headers["cache-control"] == "no-store" and answer.headers["x-robots-tag"] == "noindex"
    # The link gives no rights: the token is neither a session nor a workspace, also for a photo.
    for headers in ({"Authorization": f"Bearer {token}"}, {"X-Workspace-Id": token}):
        assert client.get(f"/api/diary/{ids['entry']}/photo", headers=headers).status_code in (400, 401, 404)


def test_public_page_respects_every_switch_and_closes():
    owner, _ = register()
    fill(owner)
    token = client.put("/api/workspace/share", json={"show_shelf": False, "show_plan": False, "show_about": False}, headers=owner).json()["token"]
    public = client.get(f"/api/shared/{token}").json()
    assert public["shelf"] is public["plan"] is public["about"] is None
    client.delete("/api/workspace/share", headers=owner)
    assert client.get(f"/api/shared/{token}").status_code == 404
    again = client.put("/api/workspace/share", json={}, headers=owner).json()["token"]
    assert again != token and len(again) >= 20


def test_the_model_is_not_given_the_diary(monkeypatch):
    owner, _ = register()
    ids = fill(owner)
    seen = []
    monkeypatch.setattr(Settings, "resolve_chat_llm", lambda self, force_probe=False: {**NO_LLM, "configured": True, "provider": "cloud", "model": "test"})
    original = RoutineAssistant.chat_messages

    def spy(self, **kwargs):
        seen.append(original(kwargs["user_text"], kwargs["history"], kwargs["profile"], kwargs["routine"], kwargs["shelf"],
                             kwargs["local_proposal"], kwargs["memories"]))
        return "Совет."

    monkeypatch.setattr(RoutineAssistant, "_try_llm_reply", spy)
    client.post("/api/chat", json={"message": "Посоветуйте что-нибудь"}, headers=owner)
    sent = json.dumps(seen, ensure_ascii=False)
    assert seen and "ТАЙНА-дневник" not in sent and "redness" not in sent and ids["photo"][40:200] not in sent and "ТАЙНА-полка" not in sent


def test_page_has_no_inline_code():
    """A strict CSP needs this, see NEXT_STEPS.md."""
    page = client.get("/").text
    assert not re.search(r"<script(?![^>]*\bsrc=)", page) and not re.search(r"<[^>]+\son\w+=", page) and "javascript:" not in page


# --- Deleting ---

@pytest.mark.parametrize("way", ["entry", "reset"])
def test_deleted_photo_and_note_leave_the_database_file(database, way):
    owner, _ = register()
    ids = fill(owner)
    marks = [ids["photo"][5000:5200].encode(), "ТАЙНА-дневник".encode()]
    assert all(m in database.read_bytes() for m in marks)
    if way == "entry":
        assert client.delete(f"/api/diary/{ids['entry']}", headers=owner).json()["entries"] == []
    else:
        client.post("/api/workspace/reset", headers=owner)
        assert client.get("/api/diary", headers=owner).json()["entries"] == []
    assert not any(m in database.read_bytes() for m in marks)
    assert client.get(f"/api/diary/{ids['entry']}/photo", headers=owner).status_code == 404
    assert not [p for p in database.parent.iterdir() if p != database], "no journal or temporary copy is left"


def test_private_answers_are_not_cached():
    owner, _ = register()
    ids = fill(owner)
    for path in ("/api/workspace", "/api/diary", f"/api/diary/{ids['entry']}/photo", "/api/chat"):
        assert client.get(path, headers=owner).headers["cache-control"] == "no-store"


# --- Uploads ---

@pytest.mark.parametrize("photo", [
    "data:image/jpeg;base64," + base64.b64encode(b"<html><script>alert(1)</script></html>").decode(),
    "data:image/svg+xml;base64,PHN2Zz4=", "data:text/html;base64,PGI+", "https://example.com/a.jpg", 'data:image/jpeg;base64,/9j/" onerror="alert(1)',
])
def test_only_real_pictures_are_accepted(photo):
    owner, _ = register()
    assert client.post("/api/diary", json={"day": DAY, "photo": photo}, headers=owner).status_code == 422
    assert client.put("/api/workspace/identity", json={"avatar_data_url": photo}, headers=owner).status_code == 422


@pytest.mark.parametrize("kind", ["JPEG", "PNG", "WEBP"])
def test_real_avatars_still_work(kind):
    owner, _ = register()
    assert client.put("/api/workspace/identity", json={"avatar_data_url": picture(60, kind)}, headers=owner).status_code == 200


def test_small_file_that_unpacks_into_gigabytes_is_refused():
    out = io.BytesIO()
    Image.new("L", (8000, 8000)).save(out, "PNG")
    owner, _ = register()
    answer = client.post("/api/scan", json={"image": "data:image/png;base64," + base64.b64encode(out.getvalue()).decode()}, headers=owner)
    assert answer.status_code == 400 and "слишком большое" in answer.json()["detail"]


def test_wrong_date_cannot_break_the_diary():
    owner, _ = register()
    body = {"name": "Крем", "category": "moisturizer", "domain": "skincare", "status": "using"}
    assert client.post("/api/shelf", json={**body, "opened_date": "вчера"}, headers=owner).status_code == 422
    item = client.post("/api/shelf", json={**body, "opened_date": DAY}, headers=owner).json()["item"]
    with app.state.store._connect() as conn:  # saved by an older version
        conn.execute("UPDATE shelf_items SET opened_date = 'вчера' WHERE id = ?", (item["id"],))
    client.post("/api/diary", json={"day": DAY, "tags": ["calm"]}, headers=owner)
    assert client.get("/api/diary", headers=owner).status_code == 200
    assert client.get("/api/today", params={"day": DAY}, headers=owner).status_code == 200


@pytest.mark.parametrize("path", ["/static/../data/routinematch.db", "/static/%2e%2e/data/routinematch.db", "/static/..%2f..%2fapp/main.py", "/data/routinematch.db"])
def test_database_and_code_are_not_served(path):
    assert client.get(path).status_code == 404
