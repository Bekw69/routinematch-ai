"""Unit tests for ingredient compatibility & honest unknown-composition handling."""

from app.ai.compatibility import CompatibilityEngine, owned_to_ref, product_to_ref
from app.catalog import get_catalog
from app.models import OwnedProductInput


def test_retinol_and_glycolic_acid_high_conflict():
    catalog = get_catalog()
    engine = CompatibilityEngine(catalog)
    retinol = product_to_ref(catalog.by_id["sk-ser-03"])
    glycolic = product_to_ref(catalog.by_id["sk-ton-01"])

    conflicts, _, _ = engine.evaluate_routine([retinol, glycolic])
    assert any(c.rule_id == "retinol_aha" and c.severity == "high" for c in conflicts)


def test_am_vitamin_c_and_pm_retinol_are_safe_across_time_windows():
    catalog = get_catalog()
    engine = CompatibilityEngine(catalog)
    vit_c = product_to_ref(catalog.by_id["sk-ser-05"])
    retinol = product_to_ref(catalog.by_id["sk-ser-04"])
    spf = product_to_ref(catalog.by_id["sk-spf-01"])

    conflicts, synergies, _ = engine.evaluate_routine([vit_c, retinol, spf])
    assert not any(c.severity == "high" for c in conflicts)
    assert any(s.rule_id == "vitc_spf" for s in synergies)


def test_manual_owned_product_with_unknown_ingredients_warns_honestly():
    catalog = get_catalog()
    engine = CompatibilityEngine(catalog)
    resolved, _ = catalog.resolve_owned_products(
        [
            OwnedProductInput(
                custom_name="Local Handmade Soap",
                category="cleanser",
                confirmed_manual=True,
                ingredients_known=False,
            )
        ]
    )
    assert len(resolved) == 1
    assert resolved[0].ingredients_known is False

    retinol = product_to_ref(catalog.by_id["sk-ser-03"])
    _, _, warnings = engine.evaluate_routine([owned_to_ref(resolved[0]), retinol])
    assert any("не указан" in w and "Local Handmade Soap" in w for w in warnings)


def test_confirmed_owned_retinol_with_explicit_active_detects_conflict_and_synergy():
    catalog = get_catalog()
    engine = CompatibilityEngine(catalog)
    resolved, _ = catalog.resolve_owned_products(
        [
            OwnedProductInput(
                custom_name="La Roche-Posay Retinol B3 Serum",
                category="serum_treatment",
                key_ingredients=["retinol"],
                ingredients_known=True,
                confirmed_manual=True,
            )
        ]
    )
    glycolic = product_to_ref(catalog.by_id["sk-ton-01"])
    ceramide_cream = product_to_ref(catalog.by_id["sk-moi-05"])

    conflicts, synergies, warnings = engine.evaluate_routine([owned_to_ref(resolved[0]), glycolic, ceramide_cream])
    assert any(c.rule_id == "retinol_aha" and c.severity == "high" for c in conflicts)
    assert any(s.rule_id == "retinol_ceramides" for s in synergies)
    assert any("SPF" in w for w in warnings)
