"""Unit tests for MCKP budget optimizer, owned-product $0 reuse, conflict repair, and rebalancing."""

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
        # All recommended items must exist in the real catalog
        catalog = get_catalog()
        for step in res.steps:
            if step.status == "recommended":
                assert step.product_id in catalog.by_id
                assert step.effective_cost_usd == catalog.by_id[step.product_id].price_usd


def test_owned_products_cost_zero_and_avoid_retinol_aha_conflict():
    agent = RoutineMatchAgent(get_catalog())
    profile = UserProfile(
        domains=["skincare"],
        skin_type="combination",
        skincare_goals=["anti_aging", "brightening", "hydration"],
        budget_usd=55.0,
        owned_products=[
            OwnedProductInput(custom_name="CeraVe Resurfacing Retinol Serum"),
            OwnedProductInput(product_id="sk-cln-01"),
        ],
        ai_mode="local",
    )
    res = agent.build_routine(profile)
    assert res.total_new_spend_usd <= 55.0

    owned_steps = [s for s in res.steps if s.status == "owned"]
    assert len(owned_steps) == 2
    assert all(s.effective_cost_usd == 0.0 for s in owned_steps)
    assert res.owned_savings_usd > 0

    # Must NOT have high-severity Retinol + AHA conflict
    assert not any(c.severity == "high" for c in res.conflicts)
    # Must not buy a duplicate cleanser or serum
    slots = [s.slot for s in res.steps]
    assert slots.count("cleanser") == 1
    assert slots.count("serum_treatment") == 1


def test_dynamic_budget_rebalancing_produces_valid_diff():
    agent = RoutineMatchAgent(get_catalog())
    profile = UserProfile(
        domains=["skincare", "haircare"],
        skin_type="dry",
        hair_type="curly",
        hair_traits=["damaged", "color_treated"],
        skincare_goals=["hydration", "barrier_repair", "brightening"],
        haircare_goals=["damage_repair", "frizz_control"],
        budget_usd=130.0,
        ai_mode="local",
    )
    high_res = agent.build_routine(profile)
    assert high_res.total_new_spend_usd <= 130.0

    tight_profile = profile.model_copy(update={"budget_usd": 50.0})
    tight_res = agent.build_routine(
        tight_profile,
        previous_steps=high_res.steps,
        previous_budget_usd=130.0,
        force_fast_local=True,
    )
    assert tight_res.total_new_spend_usd <= 50.0
    assert tight_res.total_new_spend_usd < high_res.total_new_spend_usd
    assert len(tight_res.budget_diff) > 0
    assert any(d.action in ("downgraded", "removed", "swapped") for d in tight_res.budget_diff)
