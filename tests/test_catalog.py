"""Unit tests for expanded 6-domain catalog integrity and safe owned-product recognition."""

from app.catalog import SLOT_METADATA, get_catalog
from app.models import OwnedProductInput


def test_catalog_loaded_across_all_six_domains():
    catalog = get_catalog()
    assert len(catalog.products) >= 100
    ids = [p.id for p in catalog.products]
    assert len(ids) == len(set(ids)), "Duplicate product IDs found"

    domains_present = {p.domain for p in catalog.products}
    assert domains_present == {"skincare", "haircare", "bodycare", "hands_lips", "fragrance", "makeup"}

    for p in catalog.products:
        assert p.price_usd > 0
        assert p.category in SLOT_METADATA
        assert SLOT_METADATA[p.category]["domain"] == p.domain
        assert p.estimated_days_supply >= 30


def test_dior_sauvage_is_fragrance_never_serum():
    catalog = get_catalog()
    res = catalog.inspect_owned_input(OwnedProductInput(custom_name="Dior Sauvage Eau de Parfum"))
    assert res.status == "exact_match"
    assert res.matched_product is not None
    assert res.matched_product.domain == "fragrance"
    assert res.matched_product.category == "fragrance"
    assert res.matched_product.category != "serum_treatment"


def test_unlisted_perfume_suggests_fragrance_and_asks_confirmation():
    catalog = get_catalog()
    res = catalog.inspect_owned_input(OwnedProductInput(custom_name="Creed Aventus Eau de Parfum"))
    assert res.status == "needs_confirmation"
    assert res.matched_product is None
    assert res.suggested_domain == "fragrance"
    assert res.suggested_category == "fragrance"
    assert res.ingredients_known is False
    assert res.compatibility_verified is False


def test_unknown_product_never_defaults_to_serum_or_auto_enters_routine():
    catalog = get_catalog()
    res = catalog.inspect_owned_input(OwnedProductInput(custom_name="My Unknown Soap ZZZ123"))
    assert res.status == "needs_confirmation"
    assert res.matched_product is None
    assert res.suggested_domain is None
    assert res.suggested_category is None
    assert res.ingredients_known is False
    assert res.compatibility_verified is False

    # Must NOT be silently inserted into routine
    resolved, unresolved = catalog.resolve_owned_products([OwnedProductInput(custom_name="My Unknown Soap ZZZ123")])
    assert len(resolved) == 0
    assert len(unresolved) == 1


def test_ambiguous_query_returns_candidates():
    catalog = get_catalog()
    res = catalog.inspect_owned_input(OwnedProductInput(custom_name="CeraVe Cleanser"))
    assert res.status == "ambiguous"
    assert res.matched_product is None
    assert len(res.candidates) >= 2
    assert all("CeraVe" in c.name for c in res.candidates)


def test_manual_confirmed_entry_keeps_unknown_ingredients_honest():
    catalog = get_catalog()
    res = catalog.inspect_owned_input(
        OwnedProductInput(
            custom_name="My Unknown Soap ZZZ123",
            category="body_cleanser",
            confirmed_manual=True,
        )
    )
    assert res.status == "manual_confirmed"
    assert res.matched_product is not None
    assert res.matched_product.domain == "bodycare"
    assert res.matched_product.category == "body_cleanser"
    assert res.matched_product.ingredients_known is False
    assert res.matched_product.compatibility_verified is False
    assert res.matched_product.key_ingredients == []
