"""Store preferences, the teeth and nails zones, and the public profile link."""

import uuid

import pytest
from fastapi.testclient import TestClient

from app.ai.agent import RoutineMatchAgent
from app.ai.assistant import _extract_profile_patch_from_text
from app.catalog import get_catalog
from app.main import app
from app.models import STORE_NAMES, UserProfile
from app.storage import LocalStore

client = TestClient(app)


@pytest.fixture(autouse=True)
def temporary_store(tmp_path):
    """Keep the tests out of the working database."""
    had, previous = hasattr(app.state, "store"), getattr(app.state, "store", None)
    app.state.store = LocalStore(db_path=tmp_path / "share_test.db")
    yield
    if had:
        app.state.store = previous
    else:
        del app.state.store


@pytest.fixture
def headers():
    return {"X-Workspace-Id": f"ws-test-{uuid.uuid4()}"}


def plan(**values):
    defaults = dict(domains=["skincare", "oral"], budget_usd=120, ai_mode="local")
    return RoutineMatchAgent(get_catalog()).build_routine(UserProfile(**{**defaults, **values}))


@pytest.mark.parametrize("store, name", [("kaspi", "Kaspi.kz"), ("goldapple", "Золотое Яблоко")])
def test_plan_uses_only_the_chosen_store(store, name):
    routine = plan(stores=[store], domains=["skincare", "haircare", "bodycare", "hands_lips", "oral", "nails"])
    assert routine.is_complete_routine
    assert {s.store_name for s in routine.steps if s.status == "recommended"} == {name}
    assert routine.total_new_spend_usd <= 120


def test_missing_step_names_the_store_and_not_the_budget():
    # Our catalog has no nail polish from Gold Apple.
    catalog = get_catalog()
    assert not catalog.filter_products(category="nail_polish", stores={"Золотое Яблоко"})
    agent = RoutineMatchAgent(catalog)
    profile = UserProfile(stores=["goldapple"], budget_usd=2000)
    assert agent._unavailable_slots(profile, ["nail_polish", "cleanser"]) == ["nail_polish"]
    assert agent._unavailable_slots(UserProfile(), ["nail_polish"]) == []


def test_teeth_open_the_morning_and_the_evening():
    routine = plan(domains=["skincare", "oral"])
    assert [it.slot for it in routine.schedule.am][:2] == ["toothbrush", "toothpaste"]
    assert routine.schedule.pm[0].slot == "dental_floss"
    assert "dental_floss" not in {it.slot for it in routine.schedule.am}


def test_nail_colour_adds_polish_with_remover():
    slots = {s.slot for s in plan(domains=["nails"], nails_goals=["nail_color"]).steps}
    assert slots == {"nail_polish", "nail_polish_remover"}


@pytest.mark.parametrize("text, expected, other", [
    ("подбери зубную щётку и пасту", "oral", "bodycare"),
    ("нужен уход за ногтями", "nails", "hands_lips"),
])
def test_chat_does_not_confuse_zones(text, expected, other):
    patch, _ = _extract_profile_patch_from_text(text, None, "KZT")
    assert expected in patch["domains"] and other not in patch["domains"]


def test_changing_stores_rebuilds_the_saved_plan(headers):
    body = UserProfile(domains=["skincare", "oral"], budget_usd=120, ai_mode="local").model_dump()
    assert client.post("/api/routine/generate", json=body, headers=headers).status_code == 200
    ws = client.put("/api/workspace/stores", json={"stores": ["goldapple"]}, headers=headers).json()
    assert ws["profile"]["stores"] == ["goldapple"]
    assert {s["store_name"] for s in ws["routine"]["steps"]} == {"Золотое Яблоко"}
    every = client.put("/api/workspace/stores", json={"stores": list(STORE_NAMES)}, headers=headers).json()
    assert every["profile"]["stores"] == []
    assert client.put("/api/workspace/stores", json={"stores": ["unknown"]}, headers=headers).status_code == 422


def test_shared_profile_shows_only_what_was_allowed(headers):
    body = UserProfile(domains=["skincare"], budget_usd=77, skin_type="dry", avoidances=["pregnancy_unsafe"],
                       concerns_text="личная заметка", ai_mode="local").model_dump()
    client.post("/api/routine/generate", json=body, headers=headers)
    client.put("/api/workspace/identity", json={"display_name": "Бека", "bio": "Люблю SPF"}, headers=headers)
    client.post("/api/shelf", json={"product_id": "sk-cln-01", "status": "using", "notes": "секрет"}, headers=headers)
    client.post("/api/shelf", json={"product_id": "sk-cln-02", "status": "disliked"}, headers=headers)

    share = client.put("/api/workspace/share", json={"show_plan": False}, headers=headers).json()
    page = client.get(f"/api/shared/{share['token']}")
    data = page.json()
    assert page.headers["cache-control"] == "no-store"
    assert (data["display_name"], data["bio"]) == ("Бека", "Люблю SPF")
    assert [it["name"] for it in data["shelf"]] == ["CeraVe Foaming Facial Cleanser"]
    assert data["plan"] is None and data["about"] is None
    for secret in ("секрет", "личная заметка", "pregnancy_unsafe", "budget", headers["X-Workspace-Id"], "price_usd"):
        assert secret not in page.text

    # Changing what is shown keeps the address.
    again = client.put("/api/workspace/share", json={"show_about": True}, headers=headers).json()
    assert again["token"] == share["token"]
    assert client.get(f"/api/shared/{share['token']}").json()["about"]["skin_type"] == "dry"


@pytest.mark.parametrize("turn_off", [("DELETE", "/api/workspace/share"), ("POST", "/api/workspace/reset")])
def test_link_stops_working_after_it_is_turned_off(headers, turn_off):
    token = client.put("/api/workspace/share", json={}, headers=headers).json()["token"]
    assert client.get(f"/u/{token}").status_code == 200
    client.request(*turn_off, headers=headers)
    assert client.get(f"/api/shared/{token}").status_code == 404
    new = client.put("/api/workspace/share", json={}, headers=headers).json()["token"]
    assert new != token
