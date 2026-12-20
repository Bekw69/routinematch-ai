from app.main import _get_assistant
from app.models import UserProfile


def ask(message, profile=None):
    return _get_assistant().respond(message, [], profile, None, [], "KZT")


def test_guest_can_ask_for_specific_perfumes_without_building_routine():
    answer = ask("Порекомендуй парфюм с запахом ванили")
    assert answer["proposal"] is None
    assert "Yves Saint Laurent Libre" in answer["content"]
    assert "Dior Sauvage" in answer["content"]
    assert "ваниль" in answer["content"]


def test_advice_filters_by_budget_without_fragrance_slot():
    reply = ask("Подбери ванильные духи до 60 000 ₸", UserProfile())["content"]
    assert "Libre" in reply and "Sauvage" not in reply


def test_advice_respects_exclusions_and_sensitivity():
    reply = ask("Духи без ванили")["content"]
    assert "Ноты" in reply and "ваниль" not in reply
    sensitive = UserProfile(avoidances=["fragrance_sensitive"])
    assert "чувствительность" in ask("Посоветуй духи", sensitive)["content"]


def test_no_unrelated_perfumes_for_unknown_notes():
    assert "не нашёл" in ask("Посоветуй аромат с нотами табака")["content"]


def test_replacement_stays_separate():
    assert not _get_assistant().wants_perfume_advice("Замени аромат на менее интенсивный")
