"""Essentials come first on a tight budget, and medicated products need a stated concern."""

import pytest

from app.ai.agent import RoutineMatchAgent
from app.ai.optimizer import ESSENTIAL_SLOTS, needs_stated_concern
from app.catalog import get_catalog
from app.models import UserProfile

DOMAINS = ["skincare", "haircare", "bodycare", "hands_lips", "oral"]
MEDICATED = {"ketoconazole", "zinc_pyrithione", "benzoyl_peroxide", "salicylic_acid"}


def build(budget_kzt: int, **overrides):
    values = dict(
        domains=DOMAINS,
        skin_type="unknown",
        hair_type="unknown",
        body_skin_type="unknown",
        budget_usd=budget_kzt / 500,
        ai_mode="local",
    )
    return RoutineMatchAgent(get_catalog()).build_routine(UserProfile(**{**values, **overrides}))


@pytest.mark.parametrize("budget", [10_000, 15_000, 30_000, 60_000, 125_000])
def test_empty_questionnaire_never_gets_medicated_products(budget):
    routine = build(budget)
    assert routine.total_new_spend_usd <= budget / 500 + 1e-6
    for step in routine.steps:
        assert not MEDICATED & set(step.key_ingredients), step.name


def test_essentials_are_covered_before_extras():
    routine = build(15_000)
    assert ESSENTIAL_SLOTS <= {step.slot for step in routine.steps}
    assert routine.total_new_spend_usd <= 30
    # At the minimum cost of the essentials, no extra can displace a core step.
    catalog = get_catalog().products
    minimum = sum(min(round(p.price_usd * 500) for p in catalog if p.category == slot
                      and not needs_stated_concern(p, set())) for slot in ESSENTIAL_SLOTS)
    tight = build(minimum)
    assert {step.slot for step in tight.steps} == ESSENTIAL_SLOTS
    assert tight.total_new_spend_usd <= minimum / 500


@pytest.mark.parametrize("budget", [2_000, 4_000, 5_000, 7_000, 10_000])
def test_conditioner_is_never_suggested_without_shampoo(budget):
    slots = {step.slot for step in build(budget, domains=["haircare", "skincare"]).steps}
    assert "conditioner" not in slots or "shampoo" in slots


def test_dandruff_shampoo_is_offered_when_requested():
    routine = build(30_000, haircare_goals=["dandruff_control"])
    shampoo = next(step for step in routine.steps if step.slot == "shampoo")
    product = get_catalog().by_id[shampoo.product_id]
    assert "dandruff_control" in product.target_goals


def test_salicylic_acid_need_depends_on_the_area():
    salicylic_face = next(
        p for p in get_catalog().products if p.domain == "skincare" and "salicylic_acid" in p.key_ingredients
    )
    assert needs_stated_concern(salicylic_face, {"dandruff_control"})
    assert not needs_stated_concern(salicylic_face, {"acne_control"})


def test_every_recommended_step_has_a_concrete_reason():
    for step in build(60_000).steps:
        assert any(r.startswith(("Для чего:", "Закрывает цель:")) for r in step.match_reasons), step.name
