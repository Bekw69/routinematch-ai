"""Unit tests for Hybrid Semantic RAG retrieval and hard avoidance filtering."""

from app.ai.retriever import HybridRetriever
from app.catalog import get_catalog
from app.models import UserProfile


def test_retriever_matches_free_text_dandruff_concerns():
    catalog = get_catalog()
    retriever = HybridRetriever(catalog)
    profile = UserProfile(
        domains=["haircare"],
        hair_type="straight",
        hair_traits=["oily_scalp"],
        haircare_goals=[],
        concerns_text="itchy flaky scalp with stubborn dandruff flakes",
        budget_usd=40.0,
    )
    results = retriever.retrieve(profile, domain="haircare", category="shampoo", top_k=3)
    assert len(results) >= 1
    top_ids = [r.product.id for r in results[:2]]
    assert "hr-shp-01" in top_ids or "hr-shp-02" in top_ids


def test_retriever_enforces_pregnancy_and_fragrance_avoidances():
    catalog = get_catalog()
    retriever = HybridRetriever(catalog)
    profile = UserProfile(
        domains=["skincare"],
        skin_type="sensitive",
        skincare_goals=["anti_aging", "brightening"],
        avoidances=["pregnancy_unsafe", "fragrance_sensitive"],
        budget_usd=100.0,
    )
    serums = retriever.retrieve(profile, domain="skincare", category="serum_treatment", top_k=20)
    assert len(serums) > 0
    for cand in serums:
        assert "retinol" not in cand.product.key_ingredients
        assert "pregnancy_unsafe" not in cand.product.avoid_for
        assert "fragrance_sensitive" not in cand.product.avoid_for


def test_retriever_infers_pregnancy_avoidance_from_concerns_text():
    catalog = get_catalog()
    retriever = HybridRetriever(catalog)
    profile = UserProfile(
        domains=["skincare"],
        skin_type="dry",
        skincare_goals=["anti_aging"],
        avoidances=[],
        concerns_text="I am pregnant and want safe anti-aging options for fine lines",
        budget_usd=80.0,
    )
    serums = retriever.retrieve(profile, domain="skincare", category="serum_treatment", top_k=15)
    assert all("retinol" not in c.product.key_ingredients for c in serums)
