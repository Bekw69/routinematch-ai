"""Unit tests for product catalog integrity and owned-product resolution."""

from app.catalog import SLOT_METADATA, get_catalog
from app.models import OwnedProductInput


def test_catalog_loaded_and_valid():
    catalog = get_catalog()
    assert len(catalog.products) >= 70
    ids = [p.id for p in catalog.products]
    assert len(ids) == len(set(ids)), "Duplicate product IDs found"

    for p in catalog.products:
        assert p.price_usd > 0
        assert p.category in SLOT_METADATA
        assert SLOT_METADATA[p.category]["domain"] == p.domain
        assert p.estimated_days_supply >= 30


def test_resolve_owned_catalog_id_and_fuzzy_name():
    catalog = get_catalog()
    resolved = catalog.resolve_owned_products(
        [
            OwnedProductInput(product_id="sk-ser-03"),
            OwnedProductInput(custom_name="CeraVe Foaming Facial Cleanser"),
        ]
    )
    assert len(resolved) == 2
    assert resolved[0].source == "catalog"
    assert resolved[0].product_id == "sk-ser-03"
    assert "retinol" in resolved[0].key_ingredients

    assert resolved[1].source == "catalog"
    assert resolved[1].category == "cleanser"
    assert resolved[1].product_id == "sk-cln-01"


def test_resolve_custom_unlisted_owned_products():
    catalog = get_catalog()
    resolved = catalog.resolve_owned_products(
        [
            OwnedProductInput(custom_name="La Roche-Posay Retinol B3 Anti-Aging Serum"),
            OwnedProductInput(custom_name="My Custom Glycolic Acid 10% Toning Solution"),
            OwnedProductInput(custom_name="Kerastase Sulfate-Free Bond Repair Hair Mask"),
        ]
    )
    assert resolved[0].source == "custom"
    assert resolved[0].category == "serum_treatment"
    assert "retinol" in resolved[0].key_ingredients
    assert resolved[0].usage_time == "PM"

    assert resolved[1].category == "toner_exfoliant"
    assert "aha_glycolic" in resolved[1].key_ingredients

    assert resolved[2].domain == "haircare"
    assert resolved[2].category == "hair_treatment"
    assert "bond_repair" in resolved[2].key_ingredients
