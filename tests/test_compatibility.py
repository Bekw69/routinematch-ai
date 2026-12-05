"""Unit tests for dermatological & trichological ingredient compatibility engine."""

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
    vit_c = product_to_ref(catalog.by_id["sk-ser-05"])  # AM
    retinol = product_to_ref(catalog.by_id["sk-ser-04"])  # PM
    spf = product_to_ref(catalog.by_id["sk-spf-01"])  # AM

    conflicts, synergies, _ = engine.evaluate_routine([vit_c, retinol, spf])
    assert not any(c.severity == "high" for c in conflicts)
    assert any(s.rule_id == "vitc_spf" for s in synergies)


def test_owned_custom_retinol_detects_conflict_and_ceramide_synergy():
    catalog = get_catalog()
    engine = CompatibilityEngine(catalog)
    owned = catalog.resolve_owned_products(
        [OwnedProductInput(custom_name="My Prescription Retinol 0.3% Night Serum")]
    )[0]
    glycolic = product_to_ref(catalog.by_id["sk-ton-01"])
    ceramide_cream = product_to_ref(catalog.by_id["sk-moi-05"])

    conflicts, synergies, warnings = engine.evaluate_routine([owned_to_ref(owned), glycolic, ceramide_cream])
    assert any(c.rule_id == "retinol_aha" and c.severity == "high" for c in conflicts)
    assert any(s.rule_id == "retinol_ceramides" for s in synergies)
    assert any("SPF" in w for w in warnings)
