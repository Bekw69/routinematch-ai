"""Savings add up, questions stay questions, and a change needs a request and an approval."""

import json
import uuid
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from app.ai.intent import is_question, wants_budget_change
from app.care import best_saving, estimated_monthly, monthly_cost, rank_analogs
from app.catalog import get_catalog
from app.config import Settings
from app.main import app
from app.storage import LocalStore

client = TestClient(app)
NO_LLM = {"configured": False, "provider": "none", "base_url": "", "api_key": "", "model": None}


@pytest.fixture(autouse=True)
def temporary_store(tmp_path, monkeypatch):
    had, previous = hasattr(app.state, "store"), getattr(app.state, "store", None)
    app.state.store = LocalStore(db_path=tmp_path / "money_test.db")
    monkeypatch.setattr(Settings, "resolve_chat_llm", lambda self, force_probe=False: dict(NO_LLM))
    yield
    if had:
        app.state.store = previous
    else:
        del app.state.store


@pytest.fixture
def headers():
    return {"X-Workspace-Id": f"ws-test-{uuid.uuid4()}"}


def today(headers):
    day = datetime.now(timezone.utc).date().isoformat()
    return client.get("/api/today", params={"day": day}, headers=headers).json()


def add(headers, product_id, **extra):
    return client.post("/api/shelf", json={"product_id": product_id, "status": "using", **extra}, headers=headers).json()["item"]


def analogs(headers, item):
    return client.get("/api/analogs", params={"shelf_item_id": item["id"]}, headers=headers).json()["analogs"]


# --- Savings ---

def test_summary_equals_the_best_of_several_variants(headers):
    """YSL Libre: the most alike fragrance saves little, another one in the same list saves the most.

    The summary used to take only the first variant: "up to $2.29" next to Invictus with $12.49.
    """
    item = add(headers, "fr-prf-08")
    shown = [a["monthly_saving_usd"] for a in analogs(headers, item)]
    data = today(headers)
    assert len(shown) > 1 and shown[0] < max(shown), "the case needs a first variant that is not the cheapest"
    assert data["spending"]["possible_saving_usd"] == pytest.approx(max(shown))
    assert data["ends"][0]["analog_saving_usd"] == pytest.approx(max(shown))


def test_summary_adds_the_best_variant_of_every_product(headers):
    items = [add(headers, pid) for pid in ("fr-prf-12", "sk-cln-01", "hr-shp-11")]
    best = [max((a["monthly_saving_usd"] for a in analogs(headers, it)), default=0.0) for it in items]
    data = today(headers)
    assert data["spending"]["possible_saving_usd"] == pytest.approx(sum(best), abs=1e-3)
    assert sum(e["analog_saving_usd"] for e in data["ends"]) == pytest.approx(sum(best), abs=1e-3)


def test_every_catalog_product_can_reach_its_promised_saving():
    """The cheapest match stays in the short list even when it is the least alike."""
    products = get_catalog().products
    for p in products:
        reference = {**p.model_dump(), "product_id": p.id}
        same = [c for c in products if c.category == p.category]
        everything, short = rank_analogs(reference, same, limit=1000), rank_analogs(reference, same)
        assert len(short) == min(4, len(everything))
        assert best_saving(short) == best_saving(everything), p.name
        assert len({a["product"].id for a in short}) == len(short)


def test_no_saving_when_nothing_is_cheaper_or_the_price_is_unknown(headers):
    cheap = add(headers, "fr-prf-12", price_usd=0.5)
    unknown = client.post("/api/shelf", json={"name": "Мой крем", "category": "moisturizer", "domain": "skincare"}, headers=headers).json()["item"]
    data = today(headers)
    assert analogs(headers, cheap) == [] and analogs(headers, unknown) == []
    assert data["spending"]["possible_saving_usd"] == 0
    assert data["spending"]["estimate"] == {"total_usd": 0.05, "counted": 1, "skipped": 1}


def test_currency_changes_only_the_display(headers):
    item = add(headers, "fr-prf-12")
    seen = []
    for currency in ("KZT", "USD"):
        client.put("/api/workspace/currency", json={"currency": currency}, headers=headers)
        seen.append((today(headers)["spending"]["possible_saving_usd"], max(a["monthly_saving_usd"] for a in analogs(headers, item))))
    assert seen[0] == seen[1] and seen[0][0] == pytest.approx(seen[0][1])


def test_estimate_is_price_per_thirty_days():
    items = [{"price_usd": 12, "estimated_days_supply": 60}, {"price_usd": 8, "estimated_days_supply": 80}, {"price_usd": None, "estimated_days_supply": 30}]
    assert monthly_cost(12, 60) == 6
    assert estimated_monthly(items) == {"total_usd": 9.0, "counted": 2, "skipped": 1}
    assert estimated_monthly([]) == {"total_usd": 0, "counted": 0, "skipped": 0}


# --- Questions and requests ---

QUESTIONS = [
    "Как рассчитывается экономия в месяц?", "Почему экономия такая маленькая?", "Объясни формулу стоимости в месяц",
    "Что такое бюджет в плане?", "Как считается бюджет?", "Можно узнать, как считается экономия?", "Как сделать дешевле?",
    "Сколько я сэкономлю, если снизить бюджет до 20 000 ₸?", "Расскажи, как снизить расходы", "Откуда берутся цены?",
    "По какому курсу считаются тенге?", "Как упростить уход?", "Как заменить шампунь?", "Почему ты снизил бюджет на 20%?",
]
NO_CHANGE = ["Не меняй бюджет", "Ничего не меняй, просто слишком дорого", "Слишком дорого", "Хочу дорогой крем", "Хочу уложить волосы", "Увеличь бюджет"]


@pytest.fixture
def plan(headers):
    body = {"budget_usd": 120, "currency": "KZT", "domains": ["skincare", "haircare", "bodycare"]}
    assert client.post("/api/routine/generate", json=body, headers=headers).status_code == 200
    return client.get("/api/workspace", headers=headers).json()


def ask(headers, text):
    return client.post("/api/chat", json={"message": text}, headers=headers).json()["assistant_message"]


def new_budget(message):
    return next(a["new_budget_usd"] for a in message["proposal"]["actions"] if a["action_type"] == "update_budget")


@pytest.mark.parametrize("text", QUESTIONS + NO_CHANGE)
def test_questions_and_remarks_never_offer_a_change(headers, plan, text):
    message = ask(headers, text)
    assert message["proposal"] is None and message["proposal_status"] is None
    after = client.get("/api/workspace", headers=headers).json()
    assert (after["routine"], after["profile"], after["shelf"]) == (plan["routine"], plan["profile"], plan["shelf"])


def test_question_about_savings_gets_the_formula_and_an_example(headers, plan):
    for currency, numbers in (("KZT", ("6 000 ₸", "1 500 ₸")), ("USD", ("$12", "$3"))):
        client.put("/api/workspace/currency", json={"currency": currency}, headers=headers)
        text = ask(headers, "Как рассчитывается экономия в месяц?")["content"].replace("\u00a0", " ")
        assert "× 30" in text and all(n in text for n in numbers) and "ничего не менял" in text


def test_the_formula_is_the_one_the_app_uses():
    assert monthly_cost(6000, 60) == 3000 and monthly_cost(4000, 80) == 1500


def test_question_is_answered_without_a_plan(headers):
    message = ask(headers, "Как рассчитывается экономия в месяц?")
    assert message["proposal"] is None and "× 30" in message["content"]


@pytest.mark.parametrize(("text", "expected"), [
    ("Снизь бюджет до 20 000 ₸", lambda budget, spend: 40),
    ("Уложись в 20 000 ₸", lambda budget, spend: 40),
    ("Бюджет 20 000 ₸", lambda budget, spend: 40),
    ("Сократи бюджет до 20 000 ₸", lambda budget, spend: 40),
    ("Снизь бюджет на 10 000 ₸", lambda budget, spend: budget - 20),
    ("Снизь бюджет на 20%", lambda budget, spend: budget * 0.8),
    ("Увеличь бюджет на 20%", lambda budget, spend: budget * 1.2),
    ("Сделай дешевле на 20%", lambda budget, spend: spend * 0.8),
    ("Сделай дешевле на 80%", lambda budget, spend: spend * 0.2),
    ("Сделай дешевле", lambda budget, spend: spend * 0.75),
    ("Можно дешевле?", lambda budget, spend: spend * 0.75),
    ("Объясни, как считается экономия, и сделай дешевле", lambda budget, spend: spend * 0.75),
])
def test_requests_offer_the_named_budget_and_wait_for_approval(headers, plan, text, expected):
    message = ask(headers, text)
    wanted = expected(plan["profile"]["budget_usd"], plan["routine"]["total_new_spend_usd"])
    assert new_budget(message) == pytest.approx(wanted, abs=0.011)
    assert message["proposal_status"] == "pending"
    assert message["proposal"]["projected_spend_usd"] <= new_budget(message) + 1e-6
    untouched = client.get("/api/workspace", headers=headers).json()
    assert untouched["routine"] == plan["routine"] and untouched["profile"] == plan["profile"]
    client.post("/api/chat/apply", json={"message_id": message["id"], "decision": "apply"}, headers=headers)
    assert client.get("/api/workspace", headers=headers).json()["profile"]["budget_usd"] == pytest.approx(wanted, abs=0.011)


def test_default_cut_is_named_in_the_answer(headers, plan):
    assert "на 25% меньше" in ask(headers, "Сделай дешевле")["content"]
    assert "на 25% меньше" not in ask(headers, "Сделай дешевле на 20%")["content"]


@pytest.mark.parametrize("text", ["Сделай дешевле на 95%", "Сделай дешевле на 100%", "Снизь бюджет на 0%"])
def test_impossible_percentage_is_asked_again(headers, plan, text):
    message = ask(headers, text)
    assert message["proposal"] is None and "от 1 до 90" in message["content"]


def test_one_product_can_be_made_cheaper_without_cutting_the_budget(headers, plan):
    message = ask(headers, "Замени шампунь на дешевле")
    actions = (message["proposal"] or {"actions": []})["actions"]
    assert all(a["action_type"] == "replace_slot" and a["price_delta_usd"] < 0 for a in actions)


def test_rejected_offer_changes_nothing(headers, plan):
    message = ask(headers, "Сделай дешевле")
    client.post("/api/chat/apply", json={"message_id": message["id"], "decision": "reject"}, headers=headers)
    assert client.get("/api/workspace", headers=headers).json()["routine"] == plan["routine"]


def test_formula_does_not_go_through_the_model(headers, plan, monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("a small model must not be asked for a formula")

    monkeypatch.setattr(Settings, "resolve_chat_llm", lambda self, force_probe=False: {**NO_LLM, "configured": True, "provider": "ollama", "model": "test"})
    monkeypatch.setattr("app.main.httpx.AsyncClient", forbidden)
    monkeypatch.setattr("app.ai.assistant.RoutineAssistant._try_llm_reply", forbidden)
    stream = client.post("/api/chat/stream", json={"message": QUESTIONS[0]}, headers=headers).text
    assert "× 30" in json.loads(stream)["done"]["assistant_message"]["content"]
    assert ask(headers, QUESTIONS[0])["ai_source"] == "local_catalog_helper"


def test_intent_rules_directly():
    assert all(is_question(q) for q in QUESTIONS)
    assert not any(wants_budget_change(q, has_amount=True) for q in QUESTIONS)
    assert wants_budget_change("сделайте подешевле, пожалуйста", has_amount=False)
