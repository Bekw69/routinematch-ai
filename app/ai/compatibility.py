"""Dermatological & trichological ingredient interaction engine (conflicts + synergies)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Sequence

from app.catalog import ProductCatalog
from app.models import IngredientInteraction, Product, ResolvedOwnedProduct


@dataclass
class RoutineItemRef:
    product_id: str
    name: str
    domain: str
    category: str
    usage_time: str
    key_ingredients: list[str]
    is_owned: bool = False


def product_to_ref(p: Product) -> RoutineItemRef:
    return RoutineItemRef(
        product_id=p.id,
        name=p.name,
        domain=p.domain,
        category=p.category,
        usage_time=p.usage_time,
        key_ingredients=list(p.key_ingredients),
        is_owned=False,
    )


def owned_to_ref(o: ResolvedOwnedProduct) -> RoutineItemRef:
    return RoutineItemRef(
        product_id=o.product_id,
        name=o.name,
        domain=o.domain,
        category=o.category,
        usage_time=o.usage_time,
        key_ingredients=list(o.key_ingredients),
        is_owned=True,
    )


def _extract_windows(usage_time: str) -> set[str]:
    u = usage_time.upper()
    windows: set[str] = set()
    if "AM" in u:
        windows.add("AM")
    if "PM" in u:
        windows.add("PM")
    if not windows:
        windows.add("ANY")
    return windows


def _shares_time_window(item_a: RoutineItemRef, item_b: RoutineItemRef) -> bool:
    if item_a.domain != item_b.domain:
        return False
    w_a = _extract_windows(item_a.usage_time)
    w_b = _extract_windows(item_b.usage_time)
    if "ANY" in w_a or "ANY" in w_b:
        return True
    return bool(w_a.intersection(w_b))


class CompatibilityEngine:
    """Checks ingredient conflicts, synergies, and clinical safety guidelines across a routine."""

    def __init__(self, catalog: ProductCatalog):
        self.catalog = catalog
        self.conflict_rules: list[dict] = catalog.rules.get("conflicts", [])
        self.synergy_rules: list[dict] = catalog.rules.get("synergies", [])

    def check_pair_conflict(
        self,
        item_a: RoutineItemRef,
        item_b: RoutineItemRef,
    ) -> list[IngredientInteraction]:
        """Return any conflicts between two distinct items."""
        if item_a.product_id == item_b.product_id or item_a.domain != item_b.domain:
            return []

        ing_a = set(item_a.key_ingredients)
        ing_b = set(item_b.key_ingredients)
        same_window = _shares_time_window(item_a, item_b)

        found: list[IngredientInteraction] = []
        for rule in self.conflict_rules:
            pair = rule["ingredients"]
            if len(pair) != 2:
                continue
            x, y = pair
            has_pair = (x in ing_a and y in ing_b) or (y in ing_a and x in ing_b)
            if not has_pair:
                continue
            if rule.get("same_window_only", False) and not same_window:
                continue
            found.append(
                IngredientInteraction(
                    rule_id=rule["id"],
                    kind="conflict",
                    severity=rule.get("severity", "medium"),
                    title=rule["title"],
                    products=[item_a.name, item_b.name],
                    ingredients=[x, y],
                    explanation=rule["explanation"],
                    resolution=rule.get("resolution"),
                )
            )
        return found

    def has_high_conflict_with_any(
        self,
        candidate: RoutineItemRef,
        existing_items: Iterable[RoutineItemRef],
    ) -> list[IngredientInteraction]:
        high_conflicts: list[IngredientInteraction] = []
        for other in existing_items:
            for interaction in self.check_pair_conflict(candidate, other):
                if interaction.severity == "high":
                    high_conflicts.append(interaction)
        return high_conflicts

    def evaluate_routine(
        self,
        items: Sequence[RoutineItemRef],
    ) -> tuple[list[IngredientInteraction], list[IngredientInteraction], list[str]]:
        """Inspect full routine (owned + recommended) for conflicts, synergies, and clinical advice."""
        conflicts: list[IngredientInteraction] = []
        synergies: list[IngredientInteraction] = []
        seen_conflict_keys: set[tuple[str, tuple[str, ...]]] = set()
        seen_synergy_rules: set[str] = set()

        n = len(items)
        for i in range(n):
            for j in range(i + 1, n):
                a, b = items[i], items[j]
                if a.domain != b.domain:
                    continue

                for c in self.check_pair_conflict(a, b):
                    key = (c.rule_id, tuple(sorted(c.products)))
                    if key not in seen_conflict_keys:
                        seen_conflict_keys.add(key)
                        conflicts.append(c)

                ing_a = set(a.key_ingredients)
                ing_b = set(b.key_ingredients)
                for rule in self.synergy_rules:
                    x, y = rule["ingredients"]
                    if ((x in ing_a and y in ing_b) or (y in ing_a and x in ing_b)) and rule["id"] not in seen_synergy_rules:
                        seen_synergy_rules.add(rule["id"])
                        synergies.append(
                            IngredientInteraction(
                                rule_id=rule["id"],
                                kind="synergy",
                                severity="info",
                                title=rule["title"],
                                products=[a.name, b.name],
                                ingredients=[x, y],
                                explanation=rule["explanation"],
                                resolution=None,
                            )
                        )

        # Clinical coaching & safety tips based on active ingredients present
        all_skincare_ings: set[str] = set()
        has_sunscreen = False
        for item in items:
            if item.domain == "skincare":
                all_skincare_ings.update(item.key_ingredients)
                if item.category == "sunscreen":
                    has_sunscreen = True

        warnings: list[str] = []
        if "retinol" in all_skincare_ings:
            if not has_sunscreen:
                warnings.append(
                    "Your routine includes Retinol without a sunscreen slot — daily broad-spectrum SPF 30+ is strongly recommended to prevent UV irritation."
                )
            else:
                warnings.append(
                    "Retinol guidance: start 2–3 evenings per week over moisturizer, and apply your morning SPF daily."
                )
        if "aha_glycolic" in all_skincare_ings and not has_sunscreen:
            warnings.append(
                "Glycolic acid (AHA) increases sun sensitivity — add a daily sunscreen whenever budget allows."
            )
        if "benzoyl_peroxide" in all_skincare_ings:
            warnings.append(
                "Benzoyl peroxide can bleach colored towels and pillowcases — rinse thoroughly and use white linens."
            )

        return conflicts, synergies, warnings
