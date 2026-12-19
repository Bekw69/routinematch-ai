"""Unit tests for optimizer: budget invariants, complexity levels, pinned/disliked items,
expanded domains, unified currency, and incomplete budget handling."""

from app.ai.agent import RoutineMatchAgent
from app.catalog import get_catalog
from app.models import OwnedProductInput, UserProfile


def test_budget_invariant_across_tight_to_high_budgets():
    agent = RoutineMatchAgent(get_catalog())
    for budget in [12.0, 25.0, 45.0, 75.0, 140.0]:
        profile = UserProfile(
            domains=["skincare", "haircare"],
            skin_type="oily",
            hair_type="wavy",
            hair_traits=["oily_scalp"],
            skincare_goals=["acne_control", "oil_control"],
            haircare_goals=["dandruff_control", "volume"],
            budget_usd=budget,
            ai_mode="local",
        )
        res = agent.build_routine(profile)
        assert res.total_new_spend_usd <= budget + 1e-6
        assert round(res.total_new_spend_usd + res.remaining_budget_usd, 2) == round(budget, 2)
        catalog = get_catalog()
        for step in res.steps:
            if step.status == "recommended":
                assert step.product_id in catalog.by_id
                assert step.effective_cost_usd == catalog.by_id[step.product_id].price_usd


def test_minimal_complexity_does_not_add_optional_steps_even_with_large_budget():
    agent = RoutineMatchAgent(get_catalog())
    profile = UserProfile(
        domains=["skincare", "haircare"],
        routine_complexity="minimal",
        skin_type="combination",
        hair_type="wavy",
        skincare_goals=["hydration", "brightening", "anti_aging"],
        haircare_goals=["damage_repair", "frizz_control"],
        budget_usd=300.0,
        ai_mode="local",
    )
    res = agent.build_routine(profile)
    slots = {s.slot for s in res.steps}
    assert slots == {"cleanser", "moisturizer", "sunscreen", "shampoo", "conditioner"}
    assert "serum_treatment" not in slots
    assert "toner_exfoliant" not in slots
    assert "hair_treatment" not in slots


def test_unified_kzt_currency_has_no_dollar_leaks_in_output():
    agent = RoutineMatchAgent(get_catalog())
    profile = UserProfile(
        domains=["skincare", "bodycare"],
        currency="KZT",
        skin_type="dry",
        body_skin_type="dry",
        skincare_goals=["hydration"],
        bodycare_goals=["hydration", "odor_control"],
        budget_usd=70.0,
        ai_mode="local",
    )
    res = agent.build_routine(profile)
    assert res.currency == "KZT"
    assert "₸" in res.display_total_spend and "$" not in res.display_total_spend
    assert "₸" in res.summary and "$" not in res.summary
    for step in res.steps:
        assert "₸" in step.display_price and "$" not in step.display_price


def test_insufficient_budget_marks_routine_incomplete_with_solutions():
    agent = RoutineMatchAgent(get_catalog())
    profile = UserProfile(
        domains=["skincare", "haircare", "bodycare"],
        currency="KZT",
        budget_usd=18.0,  # ~9 000 KZT — not enough for 7 core products
        ai_mode="local",
    )
    res = agent.build_routine(profile)
    assert res.total_new_spend_usd <= 18.0
    assert res.is_complete_routine is False
    assert len(res.missing_slots) >= 2
    assert len(res.budget_solutions) >= 2
    assert "неполный набор" in res.summary.lower()


def test_pinned_and_disliked_items_are_respected_during_rebalance():
    agent = RoutineMatchAgent(get_catalog())
    profile = UserProfile(
        domains=["skincare"],
        routine_complexity="minimal",
        skin_type="dry",
        skincare_goals=["hydration", "barrier_repair"],
        budget_usd=90.0,
        pinned_slots={"moisturizer": "sk-moi-05"},  # Illiyoon Cream pinned
        disliked_product_ids=["sk-cln-02", "sk-cln-08"],
        ai_mode="local",
    )
    res = agent.build_routine(profile)
    ids = {s.product_id for s in res.steps}
    assert "sk-moi-05" in ids
    assert "sk-cln-02" not in ids
    assert "sk-cln-08" not in ids

    # Rebalance to tighter budget: pinned item must stay as long as feasible
    tight = profile.model_copy(update={"budget_usd": 48.0})
    tight_res = agent.build_routine(tight, previous_steps=res.steps, previous_budget_usd=90.0)
    assert tight_res.total_new_spend_usd <= 48.0
    assert any(s.slot == "moisturizer" and s.product_id == "sk-moi-05" and s.is_pinned for s in tight_res.steps)


def test_fragrance_and_makeup_domains_respect_intensity_and_shade_honesty():
    agent = RoutineMatchAgent(get_catalog())
    profile = UserProfile(
        domains=["fragrance", "makeup", "hands_lips"],
        fragrance_families=["fresh", "citrus"],
        fragrance_intensity="light",
        fragrance_occasions=["daily_office"],
        makeup_goals=["even_tone", "defined_eyes"],
        makeup_finish="natural",
        makeup_shade_note="",  # Explicitly empty -> must NOT guess shade
        hands_lips_goals=["lip_hydration", "hand_hydration"],
        budget_usd=120.0,
        ai_mode="local",
    )
    res = agent.build_routine(profile)
    frag = next(s for s in res.steps if s.slot == "fragrance")
    frag_prod = get_catalog().by_id[frag.product_id]
    assert frag_prod.fragrance_intensity == "light"

    base = next(s for s in res.steps if s.slot == "base_makeup")
    assert base.requires_shade_match is True
    assert any("оттенок" in lim.lower() for lim in base.data_limitations)
    assert any(s.slot == "lip_balm" for s in res.steps)
    assert any(s.slot == "hand_cream" for s in res.steps)


def test_medium_conflict_and_pins():
    agent = RoutineMatchAgent(get_catalog())
    pins = {"shampoo": "hr-shp-05", "conditioner": "hr-cnd-02"}
    def build(fixed, budget=60):
        return agent.build_routine(UserProfile(domains=["haircare"], budget_usd=budget,
                                                pinned_slots=fixed, ai_mode="local"))
    both = build(pins)
    assert any(c.rule_id == "sulfates_keratin" for c in both.conflicts)
    for slot, pid in pins.items():
        result = build({slot: pid})
        assert any(step.product_id == pid for step in result.steps)
        assert len(result.steps) >= 2
        assert not any(c.rule_id == "sulfates_keratin" for c in result.conflicts)
        assert result.total_new_spend_usd <= 60
    assert build({}, 0).total_new_spend_usd == 0
    assert all(step.product_id != "hr-shp-05" for step in build({}).steps)
