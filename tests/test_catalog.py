"""Unit tests for expanded 9-zone catalog integrity, product card data, and safe owned-product recognition."""

from pathlib import Path

from app.catalog import SLOT_METADATA, get_catalog
from app.config import FRONTEND_DIR
from app.models import OwnedProductInput


def test_catalog_loaded_across_all_zones():
    catalog = get_catalog()
    assert len(catalog.products) >= 279
    ids = [p.id for p in catalog.products]
    assert len(ids) == len(set(ids)), "Duplicate product IDs found"

    domains_present = {p.domain for p in catalog.products}
    assert domains_present == {"skincare", "haircare", "bodycare", "hands_lips", "grooming", "fragrance", "makeup", "oral", "nails"}

    required_new_slots = {
        "shaving_prep",
        "aftershave",
        "beard_care",
        "heat_protectant",
        "hair_styling",
        "foot_care",
        "makeup_remover",
    }
    slots_present = {p.category for p in catalog.products}
    assert required_new_slots.issubset(slots_present)

    # Every new category must offer at least 3 choices across budget tiers
    for slot in required_new_slots:
        items = [p for p in catalog.products if p.category == slot]
        assert len(items) >= 3, f"Expected >=3 items in {slot}"
        prices = sorted(p.price_usd for p in items)
        assert prices[-1] > prices[0], f"Expected budget variety in {slot}"

    photos_verified = 0
    direct_links = 0
    for p in catalog.products:
        assert p.price_usd > 0
        assert p.category in SLOT_METADATA
        assert SLOT_METADATA[p.category]["domain"] == p.domain
        assert p.estimated_days_supply >= 30
        assert p.variant_label.strip() != ""
        assert p.store_name.strip() != ""
        assert p.product_url and p.product_url.startswith("https://")
        assert p.link_type in ("direct_product", "store_search")
        assert p.gender_focus in ("unisex", "feminine", "masculine")
        if p.link_type == "direct_product":
            direct_links += 1
        if p.image_url:
            assert p.image_url.startswith("/static/images/products/")
            rel = p.image_url.replace("/static/", "", 1)
            img_file = Path(FRONTEND_DIR) / rel
            assert img_file.exists() and img_file.stat().st_size > 1000, f"Missing image for {p.id}"
            photos_verified += 1

    # Products without a usable photo are drawn by the interface.
    assert photos_verified >= 200
    for product in (p for p in catalog.products if p.image_url):
        assert product.image_source.strip()
        assert "europharma" not in product.image_source, "Watermarked store photos are not used"
        image = FRONTEND_DIR / product.image_url.removeprefix("/static/")
        data = image.read_bytes()
        assert image.stem == product.id
        assert data.startswith((b"\xff\xd8\xff", b"\x89PNG", b"RIFF")), product.id
    assert direct_links >= 140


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


def test_every_daily_category_has_an_affordable_direct_listing():
    daily = ["cleanser", "moisturizer", "sunscreen", "shampoo", "conditioner", "body_cleanser",
             "body_moisturizer", "deodorant", "lip_balm", "hand_cream", "shaving_prep"]
    products = get_catalog().products
    for slot in daily:
        direct = [p for p in products if p.category == slot and p.link_type == "direct_product"]
        assert direct and min(p.price_usd for p in direct) <= 10, slot


def test_product_links_are_unique():
    urls = [p.product_url for p in get_catalog().products if p.link_type == "direct_product"]
    assert len(urls) == len(set(urls))
