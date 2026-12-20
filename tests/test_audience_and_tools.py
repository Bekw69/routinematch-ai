"""Women's and men's products, scanning, ingredient lists, prices, weather and the skin diary."""

import base64
import io
import uuid
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from fastapi.testclient import TestClient

from app import scan, weather
from app.ai.agent import RoutineMatchAgent
from app.catalog import DOMAIN_SLOTS, get_catalog, suits_gender
from app.composition import explain, split_list
from app.main import app
from app.models import UserProfile
from app.storage import LocalStore

client = TestClient(app)
ALL_ZONES = list(DOMAIN_SLOTS)
TODAY = datetime.now(timezone.utc).date()
JPEG = "data:image/jpeg;base64," + base64.b64encode(b"\xff\xd8\xff test").decode()


def ago(days):
    return (TODAY - timedelta(days=days)).isoformat()


@pytest.fixture(autouse=True)
def temporary_store(tmp_path):
    had, previous = hasattr(app.state, "store"), getattr(app.state, "store", None)
    app.state.store = LocalStore(db_path=tmp_path / "tools_test.db")
    weather._cache.clear()
    yield
    if had:
        app.state.store = previous
    else:
        del app.state.store


@pytest.fixture
def headers():
    return {"X-Workspace-Id": f"ws-test-{uuid.uuid4()}"}


def build(**values):
    profile = UserProfile(**{"domains": ALL_ZONES, "budget_usd": 400, "routine_complexity": "extended", "ai_mode": "local", **values})
    return RoutineMatchAgent(get_catalog()).build_routine(profile)


# --- Women's and men's products ---

@pytest.mark.parametrize("gender, hidden", [("female", "masculine"), ("male", "feminine")])
def test_plan_never_holds_products_for_the_other_gender(gender, hidden):
    for complexity in ("minimal", "standard", "extended"):
        plan = build(gender=gender, routine_complexity=complexity)
        assert plan.steps and all(get_catalog().by_id[s.product_id].gender_focus != hidden for s in plan.steps)


def test_womens_plan_has_no_beard_even_after_an_old_answer():
    plan = build(gender="female", domains=["grooming"], has_beard="beard", grooming_goals=["beard_softening", "hair_removal"])
    slots = {s.slot for s in plan.steps}
    assert "beard_care" not in slots and {"hair_removal", "aftershave"} <= slots
    assert "beard_care" not in plan.missing_slots


def test_grooming_works_for_everyone():
    for gender in ("female", "male", "unspecified"):
        plan = build(gender=gender, domains=["grooming"], shaving_habit="body")
        assert {"razor", "shaving_prep", "aftershave"} <= {s.slot for s in plan.steps} and plan.is_complete_routine
    assert "beard_care" in {s.slot for s in build(gender="male", domains=["grooming"], has_beard="beard").steps}


def test_every_zone_has_something_for_each_gender():
    catalog = get_catalog()
    for zone in ALL_ZONES:
        for gender in ("female", "male"):
            assert len(catalog.filter_products(domain=zone, gender=gender)) >= 5
    assert len(catalog.filter_products(gender="unspecified")) == len(catalog.products)


def test_switching_the_audience_rebuilds_the_plan_and_drops_foreign_pins(headers):
    client.post("/api/routine/generate", json=UserProfile(domains=["grooming", "fragrance"], gender="male", has_beard="beard", budget_usd=300, ai_mode="local").model_dump(), headers=headers)
    client.post("/api/routine/pin", json={"slot": "fragrance", "product_id": "fr-prf-09", "pinned": True}, headers=headers)
    ws = client.put("/api/workspace/audience", json={"gender": "female"}, headers=headers).json()
    assert ws["profile"]["gender"] == "female" and ws["pinned_slots"] == {}
    for step in ws["routine"]["steps"]:
        assert suits_gender(get_catalog().by_id[step["product_id"]], "female")
    # The answer about the beard is kept for the way back.
    back = client.put("/api/workspace/audience", json={"gender": "male"}, headers=headers).json()
    assert "beard_care" in {s["slot"] for s in back["routine"]["steps"]}


def test_an_old_plan_is_repaired_on_the_next_visit(headers):
    client.post("/api/routine/generate", json=UserProfile(domains=["grooming"], gender="male", has_beard="beard", budget_usd=100, ai_mode="local").model_dump(), headers=headers)
    app.state.store.set_gender(headers["X-Workspace-Id"], "female")  # what the previous version did
    steps = client.get("/api/workspace", headers=headers).json()["routine"]["steps"]
    assert steps and all(suits_gender(get_catalog().by_id[s["product_id"]], "female") for s in steps)


def test_account_and_questionnaire_share_one_setting():
    auth = client.post("/api/auth/register", json={"login": f"u{uuid.uuid4().hex[:8]}", "password": "test-pass-1", "gender_profile": "male"}).json()
    account = {"Authorization": f"Bearer {auth['token']}"}
    client.post("/api/routine/generate", json=UserProfile(gender="female", budget_usd=80, ai_mode="local").model_dump(), headers=account)
    assert client.get("/api/workspace", headers=account).json()["account"]["gender_profile"] == "female"
    ws = client.put("/api/workspace/audience", json={"gender": "unspecified"}, headers=account).json()
    assert ws["account"]["gender_profile"] == "individual" and ws["profile"]["gender"] == "unspecified"


# --- Ingredient list ---

def test_ingredient_list_is_split_and_explained():
    text = "Ingredients: Aqua (Water), 1,2-Hexanediol, Butyrospermum Parkii (Shea) Butter, Salicylic Acid 2%, Alcohol Denat., Cetearyl Alcohol, Foobarium"
    assert split_list(text) == ["aqua", "1,2-hexanediol", "butyrospermum parkii butter", "salicylic acid", "alcohol denat", "cetearyl alcohol", "foobarium"]
    result = explain(text, restrictions=["alcohol_sensitive"])
    assert result["unknown"] == ["foobarium"] and result["recognized"] == 6
    assert {"shea_butter", "salicylic_acid"} <= set(result["ingredient_ids"])
    assert len(result["alerts"]) == 1 and "спирт" in result["alerts"][0]["text"]
    # Fatty alcohols are not the drying kind.
    assert explain("Aqua, Cetearyl Alcohol", restrictions=["alcohol_sensitive"])["alerts"] == []


@pytest.mark.parametrize("allergy, text", [("ланолин", "Aqua, Lanolin"), ("отдушки", "Aqua, Parfum"), ("отдушки", "Aqua, Linalool"), ("орехи", "Argania Spinosa Kernel Oil")])
def test_allergens_are_found_in_a_list(allergy, text):
    assert explain(text, [allergy])["alerts"][0]["level"] == "danger"


def test_explained_list_is_saved_to_a_manual_product_and_checked_against_the_shelf(headers):
    item = client.post("/api/shelf", json={"name": "Сыворотка без состава", "category": "serum_treatment"}, headers=headers).json()["item"]
    client.post("/api/shelf", json={"product_id": "sk-ser-03"}, headers=headers)  # retinol
    result = client.post("/api/composition", json={"text": "Aqua, Glycolic Acid", "shelf_item_id": item["id"]}, headers=headers).json()
    assert result["saved"] and result["alerts"]
    shelf = client.get("/api/shelf", headers=headers).json()["items"]
    assert next(i for i in shelf if i["id"] == item["id"])["key_ingredients"] == ["aha_glycolic"]


# --- Scan ---

def test_barcode_check_digit():
    assert scan.valid_barcode("3337875597180") and scan.valid_barcode("96385074")
    assert not scan.valid_barcode("3337875597181") and not scan.valid_barcode("123")


def test_barcode_is_read_from_a_photo():
    zxingcpp = pytest.importorskip("zxingcpp")
    from PIL import Image
    code = zxingcpp.create_barcode("3337875597180", zxingcpp.BarcodeFormat.EAN13)
    picture = Image.fromarray(zxingcpp.write_barcode_to_image(code, scale=4)).convert("RGB")
    page = Image.new("RGB", (900, 700), "white")
    page.paste(picture.rotate(7, expand=True, fillcolor="white"), (150, 200))
    buffer = io.BytesIO()
    page.save(buffer, "JPEG")
    assert scan.read_barcode(buffer.getvalue()) == "3337875597180"


def test_scan_uses_the_open_database_then_the_vision_model(headers, monkeypatch):
    monkeypatch.setattr(scan, "lookup_barcode", lambda code: {"name": "CeraVe Foaming Cleanser", "ingredients": "Aqua"})
    found = client.post("/api/scan", json={"code": "3337875597180"}, headers=headers).json()
    assert (found["source"], found["name"]) == ("barcode", "CeraVe Foaming Cleanser")

    monkeypatch.setattr(scan, "lookup_barcode", lambda code: None)
    assert client.post("/api/scan", json={"code": "3337875597180"}, headers=headers).json()["found"] is False
    assert client.post("/api/scan", json={"code": "3337875597181"}, headers=headers).status_code == 400

    monkeypatch.setattr(scan, "read_barcode", lambda image: None)
    monkeypatch.setattr("app.config.Settings.detect_vision_model", lambda self: None)
    assert "ollama pull" in client.post("/api/scan", json={"image": JPEG}, headers=headers).json()["vision_hint"]

    monkeypatch.setattr("app.config.Settings.detect_vision_model", lambda self: "qwen2.5vl:3b")
    answer = {"message": {"content": '{"brand": "NIVEA", "name": "NIVEA Soft"}'}}
    monkeypatch.setattr(httpx.Client, "post", lambda self, url, **k: httpx.Response(200, json=answer, request=httpx.Request("POST", url)))
    assert scan.scan(JPEG, None)["name"] == "NIVEA Soft"


def test_scan_rejects_other_files(headers):
    for image in ("data:text/html;base64,PHA+", "https://example.com/a.jpg", "data:image/svg+xml;base64,PHN2Zz4="):
        assert client.post("/api/scan", json={"image": image}, headers=headers).status_code == 400
    assert client.post("/api/scan", json={}, headers=headers).status_code == 422


# --- Prices ---

def test_prices_are_compared_and_one_store_keeps_one_price(headers):
    body = {"product_id": "sk-cln-01", "store": "Wildberries", "price_usd": 1.5, "seen_on": ago(0)}
    client.post("/api/prices", json={**body, "price_usd": 2}, headers=headers)
    table = client.post("/api/prices", json=body, headers=headers).json()
    assert [(r["source"], r["price_usd"]) for r in table["rows"]][0] == ("note", 1.5)
    assert sum(r["source"] == "note" for r in table["rows"]) == 1
    assert all(link["url"].startswith("https://") for link in table["links"])
    assert client.delete(f"/api/prices/{table['rows'][0]['id']}", headers=headers).status_code == 200
    other = {"X-Workspace-Id": f"ws-test-{uuid.uuid4()}"}
    assert [r["source"] for r in client.get("/api/prices?product_id=sk-cln-01", headers=other).json()["rows"]] == ["catalog"]


# --- Weather ---

def test_weather_tips():
    winter = {"temperature": -12, "humidity": 70, "wind": 5, "uv": 1}
    assert weather.tips(winter, {"moisturizer", "lip_balm"}) == ["Мороз сушит кожу: не пропускайте крем для лица и бальзам для губ."]
    summer = {"temperature": 33, "humidity": 20, "wind": 5, "uv": 8}
    assert "SPF" in weather.tips(summer, set())[0] and len(weather.tips(summer, set())) == 2


def test_weather_is_optional_and_cached(headers, monkeypatch):
    assert client.get("/api/weather", headers=headers).json()["values"] is None
    assert client.put("/api/workspace/city", json={"city": "paris"}, headers=headers).status_code == 400
    client.put("/api/workspace/city", json={"city": "almaty"}, headers=headers)
    calls = []

    def fake(self, url, params=None, **k):
        calls.append(params)
        data = {"current": {"temperature_2m": 5.2, "relative_humidity_2m": 25, "wind_speed_10m": 3}, "daily": {"uv_index_max": [3.4]}}
        return httpx.Response(200, json=data, request=httpx.Request("GET", url))

    def offline(self, *a, **k):
        raise httpx.ConnectError("offline")

    real = httpx.Client.get
    monkeypatch.setattr(weather.httpx.Client, "get", lambda self, url, **k: offline(self) if "open-meteo" in str(url) else real(self, url, **k))
    assert client.get("/api/weather", headers=headers).json()["values"] is None
    monkeypatch.setattr(weather.httpx.Client, "get", lambda self, url, **k: fake(self, url, **k) if "open-meteo" in str(url) else real(self, url, **k))
    for _ in range(2):
        assert client.get("/api/weather", headers=headers).json()["values"]["humidity"] == 25
    assert len(calls) == 1 and set(calls[0]) == {"latitude", "longitude", "timezone", "forecast_days", "current", "daily"}


# --- Skin diary ---

def test_diary_keeps_photos_private_and_names_new_products(headers):
    client.post("/api/shelf", json={"product_id": "sk-ser-03", "opened_date": ago(5)}, headers=headers)
    body = {"day": ago(1), "tags": ["redness"], "note": "щёки", "photo": JPEG, "thumb": JPEG}
    entry = client.post("/api/diary", json=body, headers=headers).json()["entries"][0]
    assert entry["new_products"] == ["CeraVe Resurfacing Retinol Serum"] and entry["has_photo"] and "photo" not in entry
    assert client.get(f"/api/diary/{entry['id']}/photo", headers=headers).json()["photo"] == JPEG
    stranger = {"X-Workspace-Id": f"ws-test-{uuid.uuid4()}"}
    assert client.get(f"/api/diary/{entry['id']}/photo", headers=stranger).status_code == 404
    token = client.put("/api/workspace/share", json={"show_about": True}, headers=headers).json()["token"]
    assert "щёки" not in client.get(f"/api/shared/{token}").text
    client.post("/api/workspace/reset", headers=headers)
    assert client.get("/api/diary", headers=headers).json()["entries"] == []


def test_diary_rejects_empty_and_unsafe_entries(headers):
    for body in ({"day": ago(0)}, {"day": ago(0), "photo": "data:image/svg+xml;base64,AA=="}, {"day": ago(0), "tags": ["cured"]}):
        assert client.post("/api/diary", json=body, headers=headers).status_code == 422
