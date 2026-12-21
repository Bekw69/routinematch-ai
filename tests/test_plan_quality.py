"""Rules every plan follows, checked on many random questionnaires."""
import random

import pytest

from app.ai.optimizer import fits_type, price_preference
from app.main import _get_agent, metadata
from app.models import UserProfile

DOMAINS = ["skincare", "haircare", "bodycare", "hands_lips", "oral", "fragrance", "makeup", "grooming", "nails"]


def questionnaires(count, seed=11):
    meta, rng = metadata(), random.Random(seed)
    options = lambda key: [item["id"] for item in meta[key]]
    for _ in range(count):
        domains = rng.sample(DOMAINS, rng.randint(1, 5))
        profile = dict(
            gender=rng.choice(["female", "male", "unspecified"]), domains=domains,
            budget_usd=rng.choice([20, 60, 150, 600]), price_tier=rng.choice(["economy", "balanced", "premium"]),
            routine_complexity=rng.choice(options("complexities")), skin_type=rng.choice(options("skin_types")),
            hair_type=rng.choice(options("hair_types")), body_skin_type=rng.choice(options("body_skin_types")),
            avoidances=rng.sample(options("avoidances"), rng.randint(0, 2)))
        for domain in ("skincare", "haircare", "bodycare"):
            if domain in domains:
                profile[f"{domain}_goals"] = rng.sample(options(f"{domain}_goals"), rng.randint(0, 2))
        yield UserProfile(**profile)


@pytest.mark.parametrize("profile", list(questionnaires(40)), ids=lambda p: f"{p.gender}-{p.skin_type}-{p.budget_usd}")
def test_plan_rules(profile):
    agent = _get_agent()
    routine = agent.build_routine(profile, force_fast_local=True)
    bought = [s for s in routine.steps if s.status == "recommended"]
    assert sum(s.effective_cost_usd for s in bought) <= profile.budget_usd + 0.01
    ids = [s.product_id for s in bought]
    assert len(ids) == len(set(ids))
    for step in bought:
        product = agent.catalog.by_id[step.product_id]
        assert not (profile.gender == "female" and product.gender_focus == "masculine")
        assert not (profile.gender == "male" and product.gender_focus == "feminine")
        if product.domain != "fragrance":
            assert not set(profile.avoidances) & set(product.avoid_for)
        if not fits_type(product, profile):
            # Allowed only when nothing made for this type fits the budget.
            others = [p for p in agent.catalog.products if p.category == product.category and fits_type(p, profile)
                      and p.price_usd <= product.price_usd]
            assert not others, (product.name, profile.skin_type, profile.hair_type)


def test_price_level_changes_only_close_choices():
    assert price_preference(100, "premium") > price_preference(10, "premium")
    assert price_preference(10, "economy") > price_preference(100, "economy")
    assert max(price_preference(p, tier) for p in (5, 50, 500) for tier in ("economy", "balanced", "premium")) <= 8
    profile = UserProfile(domains=["skincare", "haircare"], budget_usd=1200, skin_type="dry")
    agent = _get_agent()
    spend = {tier: agent.build_routine(profile.model_copy(update={"price_tier": tier}), force_fast_local=True)
             for tier in ("economy", "premium")}
    assert spend["premium"].total_new_spend_usd > spend["economy"].total_new_spend_usd
    assert len(spend["premium"].steps) == len(spend["economy"].steps)


def test_price_level_is_saved_and_rebuilds_the_plan(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from app.main import app
    from app.storage import LocalStore

    monkeypatch.setattr(app.state, "store", LocalStore(tmp_path / "tier.db"), raising=False)
    client = TestClient(app, headers={"X-Workspace-Id": "guest-tier"})
    plan = client.post("/api/routine/generate", json={"domains": ["skincare", "haircare"], "budget_usd": 1200, "currency": "KZT"}).json()
    workspace = client.put("/api/workspace/price-tier", json={"price_tier": "premium"}).json()
    assert workspace["profile"]["price_tier"] == "premium"
    assert workspace["routine"]["total_new_spend_usd"] > plan["total_new_spend_usd"]
    assert workspace["routine"]["budget_usd"] == plan["budget_usd"]
    assert client.put("/api/workspace/price-tier", json={"price_tier": "luxury"}).status_code == 422
