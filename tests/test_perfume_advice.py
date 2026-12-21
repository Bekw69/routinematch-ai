import re

from app.main import _get_assistant
from app.models import UserProfile


def ask(message, profile=None):
    return _get_assistant().respond(message, [], profile, None, [], "KZT")


def test_guest_can_ask_for_specific_perfumes_without_building_routine():
    answer = ask("Порекомендуй парфюм с запахом ванили")
    assert answer["proposal"] is None
    items = [line for line in answer["content"].splitlines() if line.startswith("•")]
    assert len(items) == 4 and all("ваниль" in line for line in items)
    assert "Yves Saint Laurent Libre" in answer["content"]


def test_advice_filters_by_budget_without_fragrance_slot():
    reply = ask("Подбери ванильные духи до 60 000 ₸", UserProfile())["content"]
    assert "Libre" in reply and "Sauvage" not in reply
    assert all(int(re.sub(r"\D", "", line.split("—")[1].split("₸")[0])) <= 60000 for line in reply.splitlines() if line.startswith("•"))


def test_advice_respects_exclusions_and_sensitivity():
    reply = ask("Духи без ванили")["content"]
    assert "•" in reply and "ваниль" not in reply
    sensitive = UserProfile(avoidances=["fragrance_sensitive"])
    assert "чувствительность" in ask("Посоветуй духи", sensitive)["content"]


def test_no_unrelated_perfumes_for_unknown_notes():
    assert "не нашёл" in ask("Посоветуй аромат с нотами дыни")["content"]
    reply = ask("Посоветуй аромат с нотами табака")["content"]
    assert "Jazz Club" in reply and reply.count("•") == 1


def test_replacement_stays_separate():
    assert not _get_assistant().wants_perfume_advice("Замени аромат на менее интенсивный")


def chat(client, who, text):
    return client.post("/api/chat", json={"message": text}, headers={"X-Workspace-Id": who}).json()["assistant_message"]


def test_men_get_mens_perfumes_and_a_follow_up_keeps_the_topic(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from app.main import _get_assistant as assistant, app
    from app.storage import LocalStore

    monkeypatch.setattr(app.state, "store", LocalStore(tmp_path / "perfume.db"), raising=False)
    client, who = TestClient(app), "guest-perfume"
    catalog = assistant().catalog
    every = chat(client, who, "найди мне все мужские парфюмы")
    assert every["product_ids"] and all(catalog.by_id[i].gender_focus != "feminine" for i in every["product_ids"])
    assert "Sweet Tooth" not in every["content"] and "Показываю 10" in every["content"]
    winter = chat(client, who, "а какие на зиму хорошие")
    assert winter["ai_source"] == "local_catalog_helper" and "зим" in winter["content"]
    ids = winter["product_ids"]
    assert ids and all(catalog.by_id[i].gender_focus != "feminine" for i in ids)
    warm = {"vanilla", "tonka", "amber", "cocoa", "caramel", "tobacco", "leather", "patchouli", "cinnamon", "pepper"}
    assert all(warm & set(catalog.by_id[i].key_ingredients) for i in ids)
    assert "переданн" not in winter["content"] and "parfum" not in winter["content"].replace("Parfum", "")


def test_a_question_about_the_catalog_gets_products(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from app.main import app
    from app.storage import LocalStore

    monkeypatch.setattr(app.state, "store", LocalStore(tmp_path / "catalog.db"), raising=False)
    client = TestClient(app)
    answer = chat(client, "guest-catalog", "в этом сайте есть зубная паста?")
    assert answer["proposal"] is None and answer["product_ids"]
    assert "Зубная паста" in answer["content"] and "нет доступа" not in answer["content"]
