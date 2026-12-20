"""Tracker, product forecast, cheaper analogues, spending and memory."""

import uuid
from datetime import date, datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app.care import forecast, monthly_cost, periods_for, rank_analogs, spending, streak
from app.catalog import get_catalog
from app.main import app
from app.memory import blocked_ids, extract_from_message, resolve_ingredients
from app.models import UserProfile
from app.storage import LocalStore

client = TestClient(app)
TODAY = datetime.now(timezone.utc).date()


def ago(days: int) -> str:
    return (TODAY - timedelta(days=days)).isoformat()


@pytest.fixture(autouse=True)
def temporary_store(tmp_path):
    had, previous = hasattr(app.state, "store"), getattr(app.state, "store", None)
    app.state.store = LocalStore(db_path=tmp_path / "care_test.db")
    yield
    if had:
        app.state.store = previous
    else:
        del app.state.store


@pytest.fixture
def headers():
    return {"X-Workspace-Id": f"ws-test-{uuid.uuid4()}"}


def add(headers, product_id, **extra):
    return client.post("/api/shelf", json={"product_id": product_id, "status": "using", **extra}, headers=headers).json()["item"]


def today(headers, day=None):
    response = client.get("/api/today", params={"day": day or ago(0)}, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def mark(headers, period, item_id=None, done=True, day=None):
    return client.put("/api/today/marks", json={"day": day or ago(0), "period": period, "item_id": item_id, "done": done}, headers=headers)


ITEM = {"id": "a", "domain": "skincare", "category": "moisturizer", "usage_time": "Утром и вечером",
        "estimated_days_supply": 60, "pao_months": None}


# --- Forecast ---

def test_forecast_counts_calendar_days_without_marks():
    result = forecast({**ITEM, "opened_date": ago(50)}, [], TODAY)
    assert result["days_left"] == 10 and result["reason"] == "supply"
    assert result["ends_on"] == (TODAY + timedelta(days=10)).isoformat()


def test_skipped_applications_make_a_product_last_longer():
    # Ten tracked days with one use instead of two: five days of supply are left unused.
    marks = [{"day": ago(i), "period": "am", "item_id": "a"} for i in range(1, 11)]
    assert forecast({**ITEM, "opened_date": ago(50)}, marks, TODAY)["days_left"] == 15
    # Marks of other products on those days mean this one was skipped.
    other = [{"day": ago(i), "period": "am", "item_id": "b"} for i in range(1, 11)]
    assert forecast({**ITEM, "opened_date": ago(50)}, other, TODAY)["days_left"] == 20


def test_shelf_life_after_opening_can_end_first():
    result = forecast({**ITEM, "opened_date": "2026-01-31", "pao_months": 1, "estimated_days_supply": 200}, [], date(2026, 2, 10))
    assert (result["reason"], result["ends_on"], result["days_left"]) == ("pao", "2026-02-28", 18)


def test_forecast_says_what_is_missing():
    assert forecast({**ITEM, "opened_date": None}, [], TODAY) == {"missing": "opened_date"}
    assert forecast({**ITEM, "opened_date": ago(3), "estimated_days_supply": None}, [], TODAY) == {"missing": "supply"}
    assert forecast({**ITEM, "opened_date": ago(400)}, [], TODAY)["days_left"] == 0


# --- Tracker ---

def test_sunscreen_is_for_the_morning_and_shampoo_has_no_daily_duty():
    assert periods_for({"domain": "skincare", "category": "sunscreen", "usage_time": ""}) == ["am"]
    assert periods_for({"domain": "haircare", "category": "shampoo", "usage_time": "Ежедневно"}) == ["any"]


def test_streak_is_not_broken_by_an_unfinished_today():
    assert streak({ago(1), ago(2)}, TODAY) == 2
    assert streak({ago(0), ago(1), ago(3)}, TODAY) == 2
    assert streak({ago(2)}, TODAY) == 0


def test_marking_the_morning_finishes_it_and_unmarking_reopens_it(headers):
    cleanser = add(headers, "sk-cln-01")
    add(headers, "sk-spf-09")
    assert not today(headers)["week"][-1]["am"]
    one = mark(headers, "am", cleanser["id"]).json()
    assert [i["done"] for i in one["periods"]["am"]] == [True, False] and one["streak"] == 0
    both = mark(headers, "am").json()
    assert both["week"][-1]["am"] and both["streak"] == 1
    assert not mark(headers, "am", cleanser["id"], done=False).json()["week"][-1]["am"]


def test_a_finished_day_survives_shelf_changes(headers):
    add(headers, "sk-cln-01")
    mark(headers, "am")
    add(headers, "sk-moi-11")
    assert today(headers)["week"][-1]["am"]


def test_marks_reject_wrong_products_and_distant_days(headers):
    item = add(headers, "sk-spf-09")
    assert mark(headers, "pm", item["id"]).status_code == 404
    assert mark(headers, "am", item["id"], day=ago(30)).status_code == 400


def test_another_workspace_sees_nothing(headers):
    add(headers, "sk-cln-01")
    mark(headers, "am")
    other = today({"X-Workspace-Id": f"ws-test-{uuid.uuid4()}"})
    assert other["streak"] == 0 and not other["periods"]["am"]


# --- Analogues ---

def test_analogs_are_cheaper_per_month_and_alike():
    catalog = get_catalog()
    for product in catalog.products:
        reference = {**product.model_dump(), "product_id": product.id}
        for found in rank_analogs(reference, catalog.filter_products(category=product.category)):
            other = found["product"]
            assert other.id != product.id and other.category == product.category
            assert monthly_cost(other.price_usd, other.estimated_days_supply) < monthly_cost(product.price_usd, product.estimated_days_supply)
            if product.key_ingredients or product.target_goals:
                assert set(other.key_ingredients) & set(product.key_ingredients) or set(other.target_goals) & set(product.target_goals)


def test_analogs_respect_stores_and_allergies(headers):
    client.post("/api/routine/generate", json=UserProfile(stores=["kaspi"], budget_usd=100, ai_mode="local").model_dump(), headers=headers)
    expensive = max((p for p in get_catalog().products if p.category == "moisturizer"), key=lambda p: monthly_cost(p.price_usd, p.estimated_days_supply))
    client.post("/api/memories", json={"kind": "allergy", "text": "глицерин"}, headers=headers)
    found = client.get("/api/analogs", params={"product_id": expensive.id}, headers=headers).json()["analogs"]
    assert found
    for item in found:
        assert item["store_name"] == "Kaspi.kz"
        assert "glycerin" not in get_catalog().by_id[item["product_id"]].key_ingredients


def test_analogs_never_add_strong_actives_or_weaken_sun_protection():
    catalog = get_catalog()
    strong = {"retinol", "aha_glycolic", "salicylic_acid", "benzoyl_peroxide", "azelaic_acid"}
    vitamin_c = catalog.by_id["sk-ser-05"]
    for product in catalog.products:
        for found in rank_analogs({**product.model_dump(), "product_id": product.id}, catalog.filter_products(category=product.category)):
            assert not (strong & set(found["product"].key_ingredients)) - set(product.key_ingredients)
            if "SPF50" in product.name.replace(" ", ""):
                assert "SPF50" in f"{found['product'].name}{found['product'].variant_label}".replace(" ", "")
    assert all("vitamin_c" in a["product"].key_ingredients or a["shared_ingredients"]
               for a in rank_analogs({**vitamin_c.model_dump(), "product_id": vitamin_c.id}, catalog.filter_products(category="serum_treatment")))


# --- Purchases ---

def test_purchase_uses_the_paid_price_and_updates_the_plan(headers):
    plan = client.post("/api/routine/generate", json=UserProfile(budget_usd=100, ai_mode="local").model_dump(), headers=headers).json()
    step = next(s for s in plan["steps"] if s["slot"] == "moisturizer")
    body = {"product_id": step["product_id"], "price_usd": 3.21, "purchased_on": ago(0), "opened": True}
    ws = client.post("/api/purchases", json=body, headers=headers).json()["workspace"]
    item = next(i for i in ws["shelf"] if i["product_id"] == step["product_id"])
    assert (item["status"], item["price_usd"], item["opened_date"]) == ("using", 3.21, ago(0))
    assert next(s for s in ws["routine"]["steps"] if s["slot"] == "moisturizer")["status"] == "owned"
    money = today(headers)["spending"]
    assert money["month_total_usd"] == 3.21
    assert client.delete(f"/api/purchases/{money['purchases'][0]['id']}", headers=headers).status_code == 200
    assert today(headers)["spending"]["month_total_usd"] == 0


def test_cheaper_replacement_finishes_the_old_one_and_counts_the_saving(headers):
    catalog = get_catalog()
    old = add(headers, "sk-moi-01", price_usd=20)
    best = client.get("/api/analogs", params={"shelf_item_id": old["id"]}, headers=headers).json()["analogs"][0]
    body = {"product_id": best["product_id"], "price_usd": best["price_usd"], "purchased_on": ago(0), "replaces_item_id": old["id"]}
    result = client.post("/api/purchases", json=body, headers=headers).json()
    new = catalog.by_id[best["product_id"]]
    expected = (20 * 30 / old["estimated_days_supply"] - monthly_cost(new.price_usd, new.estimated_days_supply)) * new.estimated_days_supply / 30
    assert result["purchase"]["saved_usd"] == pytest.approx(expected)
    assert {i["product_id"]: i["status"] for i in result["workspace"]["shelf"]} == {"sk-moi-01": "finished", new.id: "using"}


def test_buying_again_keeps_notes_and_resets_the_opening_date(headers):
    item = add(headers, "sk-cln-01", opened_date=ago(80), notes="нравится")
    client.patch(f"/api/shelf/{item['id']}", json={"status": "finished", "in_active_routine": False}, headers=headers)
    body = {"shelf_item_id": item["id"], "price_usd": 5, "purchased_on": ago(0)}
    shelf = client.post("/api/purchases", json=body, headers=headers).json()["workspace"]["shelf"]
    assert [(i["status"], i["notes"], i["opened_date"]) for i in shelf] == [("using", "нравится", None)]


def test_manual_product_can_be_bought_again(headers):
    item = client.post("/api/shelf", json={"name": "Домашний крем", "category": "moisturizer", "estimated_days_supply": 40}, headers=headers).json()["item"]
    result = client.post("/api/purchases", json={"shelf_item_id": item["id"], "price_usd": 4, "purchased_on": ago(0), "opened": True}, headers=headers)
    assert result.status_code == 200 and len(result.json()["workspace"]["shelf"]) == 1


def test_finished_product_returns_to_the_shopping_list_without_touching_the_rest(headers):
    plan = client.post("/api/routine/generate", json=UserProfile(budget_usd=100, ai_mode="local").model_dump(), headers=headers).json()
    chosen = {s["slot"]: s["product_id"] for s in plan["steps"]}
    item = add(headers, chosen["moisturizer"])
    client.patch(f"/api/shelf/{item['id']}", json={"status": "finished", "in_active_routine": False}, headers=headers)
    after = client.get("/api/workspace", headers=headers).json()["routine"]
    assert all(s["status"] == "recommended" for s in after["steps"])
    assert after["total_new_spend_usd"] <= 100
    for step in after["steps"]:
        assert step["product_id"] == chosen.get(step["slot"], step["product_id"])
        assert not step["is_pinned"]


def test_spending_groups_by_month():
    rows = [{"purchased_on": "2026-12-03", "price_usd": 4, "saved_usd": 1}, {"purchased_on": "2026-10-30", "price_usd": 2, "saved_usd": 0}]
    result = spending(rows, date(2026, 12, 20))
    assert [(m["month"], m["total_usd"]) for m in result["months"]] == [("2026-10", 2), ("2026-11", 0), ("2026-12", 4)]
    assert result["saved_usd"] == 1


# --- Memory ---

@pytest.mark.parametrize("text, expected", [
    ("ниацинамид", {"niacinamide"}), ("аллергия на ланолин и ниацинамид", {"lanolin", "niacinamide"}),
    ("витамин С", {"vitamin_c"}), ("масло ши", {"shea_butter"}), ("мёд", {"beeswax"}), ("медь", set()), ("никель", set()),
])
def test_ingredients_are_recognized(text, expected):
    assert resolve_ingredients(text)[0] == expected


def test_allergy_removes_products_from_the_plan_and_drops_pins(headers):
    plan = client.post("/api/routine/generate", json=UserProfile(budget_usd=100, ai_mode="local").model_dump(), headers=headers).json()
    step = next(s for s in plan["steps"] if s["key_ingredients"])
    allergen = step["key_ingredients"][0]
    client.post("/api/routine/pin", json={"slot": step["slot"], "product_id": step["product_id"], "pinned": True}, headers=headers)
    from app.ai.retriever import humanize_ingredient
    ws = client.post("/api/memories", json={"kind": "allergy", "text": humanize_ingredient(allergen)}, headers=headers).json()
    assert step["slot"] not in ws["pinned_slots"]
    for s in ws["routine"]["steps"]:
        assert allergen not in get_catalog().by_id[s["product_id"]].key_ingredients
    assert ws["memories"][0]["product_ids"]
    ws = client.delete(f"/api/memories/{ws['memories'][0]['id']}", headers=headers).json()
    assert ws["memories"] == []


def test_own_products_with_an_allergen_are_flagged(headers):
    add(headers, "sk-cln-01")
    ws = client.post("/api/memories", json={"kind": "allergy", "text": "ниацинамид"}, headers=headers).json()
    assert ws["shelf"][0]["allergy_hits"] == ["ниацинамид"]


@pytest.mark.parametrize("text, found", [
    ("У меня аллергия на ретинол, что мне подойдёт?", [("allergy", "ретинол")]),
    ("не люблю ваниль и мускус", [("dislike", "ваниль"), ("dislike", "мускус")]),
    ("бывает ли аллергия на ниацинамид?", []), ("у меня нет аллергии на спирт", []), ("Сделай дешевле", []),
])
def test_chat_phrases(text, found):
    assert [(e["kind"], e["text"]) for e in extract_from_message(text)[0]] == found


def test_chat_remembers_only_after_approval(headers, monkeypatch):
    monkeypatch.setattr("app.config.Settings.resolve_chat_llm", lambda self, *a, **k: {"configured": False, "provider": "none", "model": None})
    reply = client.post("/api/chat", json={"message": "У меня аллергия на глицерин"}, headers=headers).json()["assistant_message"]
    assert reply["proposal"]["actions"][0]["action_type"] == "remember"
    assert client.get("/api/workspace", headers=headers).json()["memories"] == []
    ws = client.post("/api/chat/apply", json={"message_id": reply["id"], "decision": "apply"}, headers=headers).json()["workspace"]
    assert [(m["kind"], m["text"]) for m in ws["memories"]] == [("allergy", "глицерин")]


def test_allergy_in_a_request_already_applies_to_the_offered_set(headers, monkeypatch):
    monkeypatch.setattr("app.config.Settings.resolve_chat_llm", lambda self, *a, **k: {"configured": False, "provider": "none", "model": None})
    message = "У меня аллергия на глицерин, подбери уход для лица и тела на 25000 ₸"
    reply = client.post("/api/chat", json={"message": message}, headers=headers).json()["assistant_message"]
    blocked = blocked_ids(get_catalog(), [{"kind": "allergy", "text": "глицерин"}])
    offered = {a["product_id"] for a in reply["proposal"]["actions"] if a.get("product_id")}
    assert offered and not offered & blocked
    ws = client.post("/api/chat/apply", json={"message_id": reply["id"], "decision": "apply"}, headers=headers).json()["workspace"]
    assert {s["product_id"] for s in ws["routine"]["steps"]} == offered
    assert "глицерин" not in ws["profile"]["concerns_text"]


def test_reset_clears_daily_data_and_share_never_shows_it(headers):
    add(headers, "sk-cln-01")
    mark(headers, "am")
    client.post("/api/purchases", json={"product_id": "sk-cln-01", "price_usd": 5, "purchased_on": ago(0)}, headers=headers)
    client.post("/api/memories", json={"kind": "allergy", "text": "ланолин"}, headers=headers)
    token = client.put("/api/workspace/share", json={"show_about": True}, headers=headers).json()["token"]
    page = client.get(f"/api/shared/{token}").text
    assert "ланолин" not in page and "allergy" not in page and "purchas" not in page
    client.post("/api/workspace/reset", headers=headers)
    ws, day = client.get("/api/workspace", headers=headers).json(), today(headers)
    assert ws["memories"] == [] and day["streak"] == 0 and day["spending"]["purchases"] == []


def test_registration_moves_everything_to_the_account(headers):
    add(headers, "sk-cln-01")
    mark(headers, "am")
    client.post("/api/memories", json={"kind": "like", "text": "лёгкие текстуры"}, headers=headers)
    token = client.put("/api/workspace/share", json={}, headers=headers).json()["token"]
    login = f"user{uuid.uuid4().hex[:8]}"
    auth = client.post("/api/auth/register", json={"login": login, "password": "test-pass-1", "display_name": "Т"}, headers=headers).json()
    account = {"Authorization": f"Bearer {auth['token']}"}
    assert today(account)["streak"] == 1
    assert len(client.get("/api/workspace", headers=account).json()["memories"]) == 1
    assert client.get(f"/api/shared/{token}").json()["shelf"]
