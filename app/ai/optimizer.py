"""Exact Dynamic Programming MCKP Budget Optimizer with complexity levels, pins, disliked exclusion,
single-slot alternatives, and unified currency formatting."""

from __future__ import annotations

import re

from dataclasses import dataclass, field
from typing import Optional

from app.ai.compatibility import CompatibilityEngine, owned_to_ref, product_to_ref
from app.ai.retriever import HybridRetriever, ScoredCandidate, humanize_ingredient
from app.catalog import (
    DOMAIN_LABELS_RU,
    SLOT_METADATA,
    ProductCatalog,
    localize_usage_time,
)
from app.currency import CurrencyCode, format_amount_from_usd, price_source_label
from app.models import BudgetDiffItem, Product, ResolvedOwnedProduct, RoutineStep, UserProfile


PRICE_UNITS_PER_DOLLAR = 100

CORE_SLOT_PRIORITY_BONUS: dict[str, float] = {
    "cleanser": 225.0,
    "moisturizer": 220.0,
    "sunscreen": 210.0,
    "shampoo": 205.0,
    "conditioner": 190.0,
    "body_cleanser": 185.0,
    "body_moisturizer": 180.0,
    "lip_balm": 165.0,
    "hand_cream": 165.0,
    "shaving_prep": 180.0,
    "aftershave": 175.0,
    "fragrance": 175.0,
    "toothbrush": 200.0,
    "toothpaste": 200.0,
    "nail_care": 160.0,
}

OPTIONAL_SLOT_BASE_BONUS: dict[str, float] = {
    "makeup_remover": 105.0,
    "serum_treatment": 68.0,
    "hair_treatment": 58.0,
    "heat_protectant": 82.0,
    "hair_styling": 78.0,
    "toner_exfoliant": 44.0,
    "deodorant": 95.0,
    "bath_tools": 85.0,
    "body_treatment": 52.0,
    "foot_care": 88.0,
    "beard_care": 120.0,
    "razor": 110.0,
    "hair_removal": 100.0,
    "base_makeup": 110.0,
    "brow_lash": 100.0,
    "lip_makeup": 95.0,
    "dental_floss": 90.0,
    "mouthwash": 80.0,
    "nail_polish": 85.0,
    "nail_polish_remover": 70.0,
}

GOAL_SLOT_BOOST: dict[str, set[str]] = {
    "makeup_remover": {"makeup_removal"},
    "serum_treatment": {"acne_control", "anti_aging", "brightening", "pore_refining", "soothing", "hydration"},
    "toner_exfoliant": {"pore_refining", "brightening", "soothing", "hydration"},
    "hair_treatment": {"damage_repair", "hair_growth", "curl_definition", "frizz_control", "dandruff_control"},
    "heat_protectant": {"heat_protection"},
    "hair_styling": {"hair_styling"},
    "deodorant": {"odor_control"},
    "bath_tools": {"bath_accessories", "rough_texture"},
    "body_treatment": {"rough_texture", "body_acne"},
    "foot_care": {"foot_care"},
    "beard_care": {"beard_softening", "beard_styling"},
    "hair_removal": {"hair_removal"},
    "base_makeup": {"even_tone", "matte_finish", "dewy_glow", "natural_look"},
    "brow_lash": {"defined_eyes", "natural_look"},
    "lip_makeup": {"lip_color", "dewy_glow"},
    "dental_floss": {"gum_care", "caries_protection"},
    "mouthwash": {"fresh_breath", "gum_care"},
    "nail_polish": {"nail_color"},
    "nail_polish_remover": {"nail_color"},
}


# When the budget is tight, essentials are covered first, then supporting steps, then extras.
# Weights are far enough apart that no set of lower-tier steps can outweigh one higher-tier step.
ESSENTIAL_SLOTS = {"cleanser", "moisturizer", "sunscreen", "shampoo", "body_cleanser", "toothbrush", "toothpaste"}
SUPPORTING_SLOTS = {"conditioner", "body_moisturizer", "shaving_prep", "fragrance"}
ESSENTIAL_TIER_WEIGHT = 100_000.0
SUPPORTING_TIER_WEIGHT = 8_000.0
PINNED_WEIGHT = 1_000_000.0

# Medicated actives are offered only when the profile mentions a matching need.
TREATMENT_ACTIVE_NEEDS: dict[str, set[str]] = {
    "ketoconazole": {"dandruff_control"},
    "zinc_pyrithione": {"dandruff_control"},
    "benzoyl_peroxide": {"acne_control", "acne_prone", "body_acne"},
}
SALICYLIC_ACID_NEEDS: dict[str, set[str]] = {
    "skincare": {"acne_control", "oil_control", "pore_refining", "acne_prone", "oily"},
    "haircare": {"dandruff_control", "oily_scalp"},
}
BODY_SALICYLIC_ACID_NEEDS = {"rough_texture", "rough_bumpy", "body_acne", "foot_care"}


PREMIUM_CLOSE_POINTS = 8.0
CURL_TYPES = {"straight", "wavy", "curly", "coily"}


def spf(product: Product) -> int:
    """The SPF number from the name, 0 when there is none."""
    found = re.search(r"spf\s*-?(\d+)", f"{product.name} {product.variant_label or ''}", re.I)
    return int(found.group(1)) if found else 0


def owned_spf_note(slot: str, name: str, profile: UserProfile) -> list[str]:
    """A note when the person's own sunscreen is weaker than their phototype needs."""
    found = re.search(r"spf\s*-?(\d+)", name or "", re.I)
    if slot != "sunscreen" or not profile.phototype or profile.phototype > 2 or not found or int(found.group(1)) >= 50:
        return []
    return [f"Для фототипа I–II нужен SPF 50, а у этого крема SPF {found.group(1)}. Когда он закончится, возьмите SPF 50"]


def fits_type(product: Product, profile: UserProfile) -> bool:
    """False when the catalog says the product is for other skin or hair types than the person has."""
    def known(value):
        return value if value and value != "unknown" else None

    if product.category == "sunscreen" and profile.phototype and profile.phototype <= 2 and spf(product) < 50:
        return False  # skin that burns fast gets SPF 50 when the budget allows
    if product.domain == "skincare" and known(profile.skin_type) and product.suitable_skin_types:
        return profile.skin_type in product.suitable_skin_types
    if product.domain == "haircare" and known(profile.hair_type) in CURL_TYPES and CURL_TYPES & set(product.suitable_hair_types):
        return profile.hair_type in product.suitable_hair_types
    if product.domain == "bodycare" and known(profile.body_skin_type) and product.suitable_body_types:
        return profile.body_skin_type in product.suitable_body_types
    return True


def price_preference(price_usd: float, tier: str) -> float:
    """Points added for the price, on top of a match score of 0–100.

    Small enough that a better-suited product always wins; it decides between products that suit about equally.
    "economy" and "balanced" prefer cheaper ones, "premium" prefers pricier ones of known brands.
    """
    if tier == "premium":
        return min(6.0, 0.06 * price_usd)
    if tier == "economy":
        return max(0.0, 8.0 - 0.12 * price_usd)
    return max(0.0, 4.0 - 0.06 * price_usd)


def needs_stated_concern(product: Product, stated_needs: set[str]) -> bool:
    """True when a product treats a specific problem that the user has not mentioned."""
    if "dandruff_control" in product.target_goals and "dandruff_control" not in stated_needs:
        return True
    if "salicylic_acid" in product.key_ingredients:
        if not SALICYLIC_ACID_NEEDS.get(product.domain, BODY_SALICYLIC_ACID_NEEDS) & stated_needs:
            return True
    return any(
        active in product.key_ingredients and not needs & stated_needs
        for active, needs in TREATMENT_ACTIVE_NEEDS.items()
    )


@dataclass
class OptimizationResult:
    steps: list[RoutineStep]
    total_new_spend_usd: float
    remaining_budget_usd: float
    owned_savings_usd: float
    missing_slots: list[str] = field(default_factory=list)
    repair_notes: list[str] = field(default_factory=list)


class BudgetOptimizer:
    """Conflict-aware routine optimizer respecting routine complexity, pinned items, and exact budget."""

    def __init__(
        self,
        catalog: ProductCatalog,
        retriever: HybridRetriever,
        compatibility: CompatibilityEngine,
    ):
        self.catalog = catalog
        self.retriever = retriever
        self.compatibility = compatibility

    def _requested_slots(
        self,
        profile: UserProfile,
        owned_slots: Optional[set[str]] = None,
    ) -> list[str]:
        """Select ONLY slots appropriate for chosen domains, routine_complexity, and goals.
        Optional steps are never forced just because the budget allows them.
        """
        owned_s = owned_slots or set()
        complexity = profile.routine_complexity
        slots: list[str] = []

        if "skincare" in profile.domains:
            slots.extend(["cleanser", "moisturizer", "sunscreen"])
            skin_goals = set(profile.skincare_goals)
            if (
                "makeup_removal" in skin_goals
                or profile.uses_makeup in ("sometimes", "daily")
                or "makeup_remover" in owned_s
            ):
                slots.insert(0, "makeup_remover")
            if complexity == "standard":
                if skin_goals.intersection(GOAL_SLOT_BOOST["serum_treatment"]) or "serum_treatment" in owned_s:
                    slots.insert(1, "serum_treatment")
                if "toner_exfoliant" in owned_s:
                    slots.insert(1, "toner_exfoliant")
            elif complexity == "extended":
                slots.insert(1, "serum_treatment")
                slots.insert(1, "toner_exfoliant")
            else:  # minimal
                # Keep already-owned optional skincare items integrated at $0 without buying new ones
                if "serum_treatment" in owned_s:
                    slots.insert(1, "serum_treatment")
                if "toner_exfoliant" in owned_s:
                    slots.insert(1, "toner_exfoliant")

        if "haircare" in profile.domains:
            slots.extend(["shampoo", "conditioner"])
            hair_goals = set(profile.haircare_goals)
            if complexity == "extended":
                slots.append("hair_treatment")
            elif complexity == "standard":
                if hair_goals.intersection(GOAL_SLOT_BOOST["hair_treatment"]) or "hair_treatment" in owned_s:
                    slots.append("hair_treatment")
            elif "hair_treatment" in owned_s:
                slots.append("hair_treatment")
            if "heat_protection" in hair_goals or "heat_protectant" in owned_s:
                slots.append("heat_protectant")
            if "hair_styling" in hair_goals or "hair_styling" in owned_s:
                slots.append("hair_styling")

        if "bodycare" in profile.domains:
            slots.extend(["body_cleanser", "body_moisturizer"])
            body_goals = set(profile.bodycare_goals)
            if "bath_accessories" in body_goals or complexity == "extended" or "bath_tools" in owned_s:
                slots.append("bath_tools")
            if "odor_control" in body_goals or complexity in ("standard", "extended") or "deodorant" in owned_s:
                if complexity != "minimal" or "odor_control" in body_goals or "deodorant" in owned_s:
                    slots.append("deodorant")
            if (
                (complexity == "extended" and body_goals.intersection({"rough_texture", "body_acne"}))
                or (complexity == "standard" and body_goals.intersection({"rough_texture", "body_acne"}))
                or "body_treatment" in owned_s
            ):
                slots.append("body_treatment")

        if "hands_lips" in profile.domains:
            hl_goals = set(profile.hands_lips_goals)
            if not hl_goals:
                slots.extend(["lip_balm", "hand_cream"])
                if complexity == "extended" or "foot_care" in owned_s:
                    slots.append("foot_care")
            else:
                if "lip_hydration" in hl_goals or "lip_balm" in owned_s or "barrier_repair" in hl_goals:
                    slots.append("lip_balm")
                if "hand_hydration" in hl_goals or "hand_cream" in owned_s or "barrier_repair" in hl_goals:
                    slots.append("hand_cream")
                if "foot_care" in hl_goals or "foot_care" in owned_s:
                    slots.append("foot_care")
                if not any(s in slots for s in ("lip_balm", "hand_cream", "foot_care")):
                    slots.extend(["lip_balm", "hand_cream"])

        if "oral" in profile.domains:
            slots.extend(["toothbrush", "toothpaste"])
            oral_goals = set(profile.oral_goals)
            if complexity != "minimal" or "gum_care" in oral_goals or "dental_floss" in owned_s:
                slots.append("dental_floss")
            if complexity == "extended" or "fresh_breath" in oral_goals or "mouthwash" in owned_s:
                slots.append("mouthwash")

        if "nails" in profile.domains:
            nails_goals = set(profile.nails_goals)
            if not nails_goals or nails_goals & {"nail_strength", "cuticle_care"} or "nail_care" in owned_s:
                slots.append("nail_care")
            if "nail_color" in nails_goals or "nail_polish" in owned_s:
                slots.append("nail_polish")
            if "nail_color" in nails_goals or "nail_polish_remover" in owned_s:
                slots.append("nail_polish_remover")

        if "grooming" in profile.domains:
            gr_goals = set(profile.grooming_goals)
            wants_shaving = (
                profile.shaving_habit in ("face", "body", "both")
                or bool(gr_goals.intersection({"shaving_comfort", "aftershave_soothing"}))
                or "shaving_prep" in owned_s
                or "aftershave" in owned_s
            )
            wants_removal = "hair_removal" in gr_goals or "hair_removal" in owned_s
            # An old answer about a beard must not bring beard products into a women's plan.
            wants_beard = profile.gender != "female" and (
                profile.has_beard in ("stubble", "beard")
                or bool(gr_goals.intersection({"beard_softening", "beard_styling"}))
                or "beard_care" in owned_s
            )
            if wants_removal:
                slots.extend(["hair_removal", "aftershave"])
            if wants_beard:
                slots.append("beard_care")
            if wants_shaving or not (wants_beard or wants_removal):
                # Also the calm default when the zone is chosen without details
                slots.extend(["shaving_prep", "aftershave"])
                if complexity != "minimal" or "razor" in owned_s:
                    slots.append("razor")

        if "fragrance" in profile.domains:
            slots.append("fragrance")

        if "makeup" in profile.domains:
            mk_goals = set(profile.makeup_goals)
            added_mk: list[str] = []
            if mk_goals.intersection({"even_tone", "matte_finish", "dewy_glow"}) or "base_makeup" in owned_s:
                added_mk.append("base_makeup")
            if mk_goals.intersection({"defined_eyes", "natural_look"}) or "brow_lash" in owned_s:
                added_mk.append("brow_lash")
            if mk_goals.intersection({"lip_color"}) or "lip_makeup" in owned_s:
                added_mk.append("lip_makeup")
            if not added_mk:
                # Default calm minimal makeup starter when user selected makeup without specific goals
                added_mk = ["brow_lash", "lip_makeup"] if complexity != "extended" else ["base_makeup", "brow_lash", "lip_makeup"]
            slots.extend(added_mk)

        # Preserve canonical display order and deduplicate
        unique_slots = list(dict.fromkeys(slots))
        unique_slots.sort(key=lambda s: SLOT_METADATA[s]["order"])
        return unique_slots

    def _slot_utility_bonus(self, slot: str, profile: UserProfile) -> float:
        if slot in CORE_SLOT_PRIORITY_BONUS:
            return CORE_SLOT_PRIORITY_BONUS[slot]
        bonus = OPTIONAL_SLOT_BASE_BONUS.get(slot, 40.0)
        all_goals = set(
            profile.skincare_goals
            + profile.haircare_goals
            + profile.bodycare_goals
            + profile.hands_lips_goals
            + profile.oral_goals
            + profile.nails_goals
            + profile.grooming_goals
            + profile.makeup_goals
        )
        if all_goals.intersection(GOAL_SLOT_BOOST.get(slot, set())):
            bonus += 20.0
        return bonus

    def _build_candidates_by_slot(
        self,
        profile: UserProfile,
        owned_products: list[ResolvedOwnedProduct],
        slots_to_buy: list[str],
        restricted_ids: Optional[set[str]] = None,
    ) -> dict[str, list[ScoredCandidate]]:
        owned_refs = [owned_to_ref(o) for o in owned_products]
        candidates_by_slot: dict[str, list[ScoredCandidate]] = {}
        _, stated_needs = self.retriever._expand_query(profile)

        for slot in slots_to_buy:
            meta = SLOT_METADATA[slot]
            # If user pinned a specific catalog product for this slot, keep ONLY that pinned product (if within budget)
            pinned_pid = profile.pinned_slots.get(slot)
            if pinned_pid in self.catalog.by_id and pinned_pid not in profile.blocked_product_ids:
                pinned_prod = self.catalog.by_id[pinned_pid]
                if pinned_prod.category == slot and pinned_prod.price_usd <= profile.budget_usd + 1e-6:
                    # Score it via retriever to obtain match_reasons & limitations
                    scored_list = self.retriever.retrieve(
                        profile=profile,
                        owned_products=owned_products,
                        domain=meta["domain"],
                        category=slot,
                        max_price=profile.budget_usd,
                        exclude_ids=set(),
                        top_k=25,
                    )
                    pinned_cand = next((c for c in scored_list if c.product.id == pinned_pid), None)
                    if pinned_cand is None:
                        pinned_cand = ScoredCandidate(
                            product=pinned_prod,
                            match_score=85.0,
                            semantic_score=0.5,
                            type_fit_score=0.8,
                            goal_fit_score=0.8,
                            synergy_bonus=0.0,
                            match_reasons=["Закреплено вами для этого шага"],
                            data_limitations=(
                                ["Оттенок не указан — перед покупкой подберите оттенок и подтон."]
                                if pinned_prod.requires_shade_match and not profile.makeup_shade_note
                                else []
                            ),
                        )
                    else:
                        pinned_cand.match_reasons = ["Закреплено вами"] + pinned_cand.match_reasons[:3]
                    candidates_by_slot[slot] = [pinned_cand]
                    continue

            ranked = self.retriever.retrieve(
                profile=profile,
                owned_products=owned_products,
                domain=meta["domain"],
                category=slot,
                max_price=profile.budget_usd,
                top_k=len(self.catalog.products),
            )
            ranked = [c for c in ranked if not needs_stated_concern(c.product, stated_needs)] or ranked
            # A product made for another skin or hair type is used only when nothing made for this one fits the budget.
            ranked = [c for c in ranked if fits_type(c.product, profile)] or ranked
            if slot == "shampoo" and profile.hair_type in (None, "", "unknown"):
                ranked = [c for c in ranked if "clarifying" not in c.product.name.lower()]
            if restricted_ids is not None:
                filtered_by_ids = [c for c in ranked if c.product.id in restricted_ids]
                if filtered_by_ids:
                    ranked = filtered_by_ids

            safe_ranked: list[ScoredCandidate] = []
            for cand in ranked:
                ref = product_to_ref(cand.product)
                if not self.compatibility.has_high_conflict_with_any(ref, owned_refs):
                    safe_ranked.append(cand)

            pool = safe_ranked or ranked
            # Keep the cheapest options too, so a small budget can still cover the step.
            cheapest = sorted(pool[8:], key=lambda c: c.product.price_usd)[:3]
            extra = []
            if profile.price_tier == "premium" and pool:
                # Pricier products that suit almost as well as the best one.
                close = [c for c in pool[8:30] if c.match_score >= pool[0].match_score - PREMIUM_CLOSE_POINTS]
                extra = sorted(close, key=lambda c: -c.product.price_usd)[:3]
            candidates_by_slot[slot] = list({c.product.id: c for c in pool[:8] + cheapest + extra}.values())

        return candidates_by_slot

    def _solve_mckp_dp(
        self,
        slots_to_buy: list[str],
        candidates_by_slot: dict[str, list[ScoredCandidate]],
        profile: UserProfile,
        budget_usd: float,
    ) -> dict[str, ScoredCandidate]:
        max_units = max(0, int(budget_usd * PRICE_UNITS_PER_DOLLAR + 1e-8))
        if max_units == 0 or not slots_to_buy:
            return {}

        dp: dict[int, tuple[float, dict[str, ScoredCandidate]]] = {0: (0.0, {})}

        for slot in slots_to_buy:
            cands = candidates_by_slot.get(slot, [])
            is_pinned = slot in profile.pinned_slots
            slot_bonus = self._slot_utility_bonus(slot, profile)
            if is_pinned:
                slot_bonus += PINNED_WEIGHT
            elif slot in ESSENTIAL_SLOTS:
                slot_bonus += ESSENTIAL_TIER_WEIGHT
            elif slot in SUPPORTING_SLOTS:
                slot_bonus += SUPPORTING_TIER_WEIGHT
            next_dp: dict[int, tuple[float, dict[str, ScoredCandidate]]] = {}

            # Option 0: skip slot if budget is insufficient
            for cost, (util, choice_map) in dp.items():
                if cost not in next_dp or util > next_dp[cost][0]:
                    next_dp[cost] = (util, choice_map)

            for cand in cands:
                c_units = round(cand.product.price_usd * PRICE_UNITS_PER_DOLLAR)
                if c_units > max_units:
                    continue
                value_tiebreak = price_preference(cand.product.price_usd, profile.price_tier)
                item_utility = slot_bonus + cand.match_score + value_tiebreak

                for prev_cost, (prev_util, prev_map) in dp.items():
                    new_cost = prev_cost + c_units
                    if new_cost > max_units:
                        continue
                    new_util = prev_util + item_utility
                    existing = next_dp.get(new_cost)
                    if existing is None or new_util > existing[0]:
                        new_map = dict(prev_map)
                        new_map[slot] = cand
                        next_dp[new_cost] = (new_util, new_map)

            pruned: dict[int, tuple[float, dict[str, ScoredCandidate]]] = {}
            best_so_far = -1.0
            for cost in sorted(next_dp.keys()):
                util, cmap = next_dp[cost]
                if util > best_so_far + 1e-9:
                    pruned[cost] = (util, cmap)
                    best_so_far = util
            dp = pruned

        best_state = max(dp.values(), key=lambda x: x[0])
        return best_state[1]

    def _repair_conflicts(
        self,
        chosen: dict[str, ScoredCandidate],
        owned_products: list[ResolvedOwnedProduct],
        candidates_by_slot: dict[str, list[ScoredCandidate]],
        budget_usd: float,
        pinned_slots: dict[str, str],
    ) -> tuple[dict[str, ScoredCandidate], list[str]]:
        notes: list[str] = []
        owned_refs = [owned_to_ref(o) for o in owned_products]
        result = dict(chosen)

        slot_keep_priority = {
            "cleanser": 6,
            "moisturizer": 6,
            "sunscreen": 6,
            "shampoo": 6,
            "conditioner": 5,
            "serum_treatment": 4,
            "hair_treatment": 3,
            "toner_exfoliant": 2,
        }

        for _ in range(5):
            all_refs = list(owned_refs) + [product_to_ref(c.product) for c in result.values()]
            conflicts, _, _ = self.compatibility.evaluate_routine(all_refs)
            high_conflicts = [c for c in conflicts if c.severity == "high"]
            if not high_conflicts:
                break

            target_conflict = high_conflicts[0]
            involved_slots = [
                slot
                for slot, cand in result.items()
                if cand.product.name in target_conflict.products and slot not in pinned_slots
            ]
            if not involved_slots:
                break

            involved_slots.sort(key=lambda s: (slot_keep_priority.get(s, 1), result[s].match_score))
            slot_to_fix = involved_slots[0]
            old_cand = result[slot_to_fix]
            other_spend = sum(c.product.price_usd for s, c in result.items() if s != slot_to_fix)
            max_allowed_price = round(budget_usd - other_spend + 1e-6, 2)

            other_refs = list(owned_refs) + [
                product_to_ref(c.product) for s, c in result.items() if s != slot_to_fix
            ]

            replacement: Optional[ScoredCandidate] = None
            for alt in candidates_by_slot.get(slot_to_fix, []):
                if alt.product.id == old_cand.product.id or alt.product.price_usd > max_allowed_price:
                    continue
                if not self.compatibility.has_high_conflict_with_any(product_to_ref(alt.product), other_refs):
                    replacement = alt
                    break

            if replacement:
                result[slot_to_fix] = replacement
                notes.append(
                    f"Снижен риск конфликта активов: вместо {old_cand.product.name} подобрано {replacement.product.name}."
                )
            else:
                if not SLOT_METADATA[slot_to_fix]["is_core"]:
                    del result[slot_to_fix]
                    notes.append(
                        f"Убран дополнительный шаг ({old_cand.product.name}), чтобы избежать конфликта активов."
                    )
                else:
                    break

        return result, notes

    def _improve_goal_coverage(
        self,
        chosen: dict[str, ScoredCandidate],
        owned_products: list[ResolvedOwnedProduct],
        candidates_by_slot: dict[str, list[ScoredCandidate]],
        profile: UserProfile,
    ) -> dict[str, ScoredCandidate]:
        requested = set(
            profile.skincare_goals
            + profile.haircare_goals
            + profile.bodycare_goals
            + profile.hands_lips_goals
            + profile.oral_goals
            + profile.nails_goals
            + profile.grooming_goals
            + profile.makeup_goals
        )
        if not requested or not chosen:
            return chosen

        owned_refs = [owned_to_ref(o) for o in owned_products]
        result = dict(chosen)

        def covered_goals(mapping: dict[str, ScoredCandidate]) -> set[str]:
            cov: set[str] = set()
            for cand in mapping.values():
                cov.update(cand.product.target_goals)
            for o in owned_products:
                if o.product_id in self.catalog.by_id:
                    cov.update(self.catalog.by_id[o.product_id].target_goals)
            return cov

        for _ in range(3):
            missing = requested - covered_goals(result)
            if not missing:
                break

            best_swap: Optional[tuple[str, ScoredCandidate, float]] = None
            current_spend = sum(c.product.price_usd for c in result.values())

            for slot, old_cand in result.items():
                if slot in profile.pinned_slots:
                    continue
                other_goals = set()
                for s2, c2 in result.items():
                    if s2 != slot:
                        other_goals.update(c2.product.target_goals)
                for o in owned_products:
                    if o.product_id in self.catalog.by_id:
                        other_goals.update(self.catalog.by_id[o.product_id].target_goals)

                lost_goals = (set(old_cand.product.target_goals) & requested) - other_goals
                other_refs = list(owned_refs) + [
                    product_to_ref(c.product) for s2, c in result.items() if s2 != slot
                ]
                max_price = round(profile.budget_usd - (current_spend - old_cand.product.price_usd) + 1e-6, 2)

                for alt in candidates_by_slot.get(slot, []):
                    if alt.product.id == old_cand.product.id or alt.product.price_usd > max_price:
                        continue
                    alt_goals = set(alt.product.target_goals)
                    gained = alt_goals & missing
                    still_lost = lost_goals - alt_goals
                    net_gain = len(gained) - len(still_lost)
                    if net_gain <= 0:
                        continue
                    if alt.match_score < old_cand.match_score - 14.0:
                        continue
                    if self.compatibility.has_high_conflict_with_any(product_to_ref(alt.product), other_refs):
                        continue
                    gain_score = net_gain * 20.0 + (alt.match_score - old_cand.match_score)
                    if best_swap is None or gain_score > best_swap[2]:
                        best_swap = (slot, alt, gain_score)

            if best_swap is None:
                break
            swap_slot, swap_cand, _ = best_swap
            result[swap_slot] = swap_cand

        return result

    @staticmethod
    def _build_rationale_ru(cand: ScoredCandidate) -> str:
        if cand.match_reasons:
            base = ". ".join(cand.match_reasons[:3]) + "."
        else:
            p = cand.product
            if p.key_ingredients:
                ings = ", ".join(humanize_ingredient(i) for i in p.key_ingredients[:3])
                base = f"Базовое средство для категории «{SLOT_METADATA[p.category]['label']}» (ключевые компоненты: {ings})."
            else:
                base = f"Подобрано для категории «{SLOT_METADATA[p.category]['label']}» с учётом вашего бюджета."
        return base

    def get_slot_alternatives(
        self,
        slot: str,
        profile: UserProfile,
        owned_products: list[ResolvedOwnedProduct],
        current_product_id: Optional[str] = None,
        other_steps: Optional[list[RoutineStep]] = None,
        limit: int = 5,
    ) -> list[dict]:
        """Return conflict-safe single-slot alternatives with clear Russian difference notes."""
        if slot not in SLOT_METADATA:
            return []
        meta = SLOT_METADATA[slot]
        currency = profile.currency
        current_prod = self.catalog.by_id.get(current_product_id or "")

        cands = self.retriever.retrieve(
            profile=profile,
            owned_products=owned_products,
            domain=meta["domain"],
            category=slot,
            max_price=None,
            exclude_ids={current_product_id} if current_product_id else set(),
            top_k=15,
        )

        other_refs = [owned_to_ref(o) for o in owned_products]
        for s in other_steps or []:
            if s.slot != slot and s.product_id in self.catalog.by_id:
                other_refs.append(product_to_ref(self.catalog.by_id[s.product_id]))

        results: list[dict] = []
        for cand in cands:
            p = cand.product
            if self.compatibility.has_high_conflict_with_any(product_to_ref(p), other_refs):
                continue
            delta_usd = round(p.price_usd - (current_prod.price_usd if current_prod else 0.0), 2)
            diffs: list[str] = []
            if current_prod:
                if delta_usd < -0.5:
                    diffs.append(f"Дешевле на {format_amount_from_usd(abs(delta_usd), currency)}")
                elif delta_usd > 0.5:
                    diffs.append(f"Дороже на {format_amount_from_usd(delta_usd, currency)}")
                else:
                    diffs.append("Сопоставимая цена")
            if p.domain == "fragrance" and p.fragrance_intensity:
                intensity_map = {"light": "лёгкий шлейф", "moderate": "умеренный шлейф", "strong": "насыщенный шлейф"}
                diffs.append(intensity_map.get(p.fragrance_intensity, p.fragrance_intensity))
            if p.domain == "makeup" and p.makeup_finish:
                finish_map = {"natural": "естественный финиш", "dewy": "сияющий финиш", "matte": "матовый финиш"}
                diffs.append(finish_map.get(p.makeup_finish, p.makeup_finish))
            if p.key_ingredients:
                new_ings = (
                    set(p.key_ingredients) - set(current_prod.key_ingredients)
                    if current_prod
                    else set(p.key_ingredients)
                )
                if new_ings:
                    diffs.append("Акцент: " + ", ".join(humanize_ingredient(i) for i in list(new_ings)[:2]))

            sign = "+" if delta_usd > 0 else ("−" if delta_usd < 0 else "")
            display_delta = (
                f"{sign}{format_amount_from_usd(abs(delta_usd), currency)}" if abs(delta_usd) > 0.01 else "без разницы"
            )
            results.append(
                {
                    "product_id": p.id,
                    "name": p.name,
                    "brand": p.brand,
                    "variant_label": p.variant_label,
                    "size_ml": p.size_ml,
                    "gender_focus": p.gender_focus,
                    "image_url": p.image_url,
                    "image_source": p.image_source,
                    "store_name": p.store_name,
                    "product_url": p.product_url,
                    "link_type": p.link_type,
                    "price_usd": p.price_usd,
                    "display_price": format_amount_from_usd(p.price_usd, currency),
                    "price_delta_usd": delta_usd,
                    "display_delta": display_delta,
                    "usage_time": localize_usage_time(p.usage_time),
                    "key_ingredients": [humanize_ingredient(i) for i in p.key_ingredients],
                    "differences": diffs[:3],
                    "match_reasons": cand.match_reasons[:3],
                    "data_limitations": cand.data_limitations,
                    "requires_shade_match": p.requires_shade_match,
                }
            )
            if len(results) >= limit:
                break
        return results

    def optimize(
        self,
        profile: UserProfile,
        owned_products: list[ResolvedOwnedProduct],
        restricted_ids: Optional[set[str]] = None,
    ) -> OptimizationResult:
        currency = profile.currency
        owned_slots_in_domains = {o.category for o in owned_products if o.domain in profile.domains}
        requested_slots = self._requested_slots(profile, owned_slots=owned_slots_in_domains)

        owned_by_slot: dict[str, ResolvedOwnedProduct] = {}
        extra_owned: list[ResolvedOwnedProduct] = []
        for item in owned_products:
            if item.domain not in profile.domains:
                continue
            if item.category in requested_slots and item.category not in owned_by_slot:
                owned_by_slot[item.category] = item
            else:
                extra_owned.append(item)

        slots_to_buy = [slot for slot in requested_slots if slot not in owned_by_slot]

        candidates_by_slot = self._build_candidates_by_slot(
            profile=profile,
            owned_products=owned_products,
            slots_to_buy=slots_to_buy,
            restricted_ids=restricted_ids,
        )

        chosen = self._solve_mckp_dp(
            slots_to_buy=slots_to_buy,
            candidates_by_slot=candidates_by_slot,
            profile=profile,
            budget_usd=profile.budget_usd,
        )

        # A conditioner without any shampoo is not a usable step.
        has_shampoo = "shampoo" in chosen or any(o.category == "shampoo" for o in owned_products)
        if "conditioner" in chosen and not has_shampoo and "conditioner" not in profile.pinned_slots:
            chosen = self._solve_mckp_dp(
                slots_to_buy=[slot for slot in slots_to_buy if slot != "conditioner"],
                candidates_by_slot=candidates_by_slot,
                profile=profile,
                budget_usd=profile.budget_usd,
            )

        chosen, repair_notes = self._repair_conflicts(
            chosen=chosen,
            owned_products=owned_products,
            candidates_by_slot=candidates_by_slot,
            budget_usd=profile.budget_usd,
            pinned_slots=profile.pinned_slots,
        )

        chosen = self._improve_goal_coverage(
            chosen=chosen,
            owned_products=owned_products,
            candidates_by_slot=candidates_by_slot,
            profile=profile,
        )

        # Check the final selection after goal coverage, including medium conflicts.
        fixed = [owned_to_ref(o) for o in owned_products]
        for _ in range(len(chosen) + 1):
            conflicts, _, _ = self.compatibility.evaluate_routine(
                fixed + [product_to_ref(c.product) for c in chosen.values()]
            )
            risks = [c for c in conflicts if c.severity in ("high", "medium")]
            if not risks:
                break
            affected = {name for risk in risks for name in risk.products}
            options = []
            for slot, current in chosen.items():
                if slot in profile.pinned_slots or current.product.name not in affected:
                    continue
                others = [c.product for key, c in chosen.items() if key != slot]
                available = round(profile.budget_usd - sum(p.price_usd for p in others), 2)
                refs = fixed + [product_to_ref(p) for p in others]
                for alt in candidates_by_slot[slot]:
                    if alt.product.price_usd > available or alt.product.id == current.product.id:
                        continue
                    trial, _, _ = self.compatibility.evaluate_routine(refs + [product_to_ref(alt.product)])
                    if not any(alt.product.name in risk.products and risk.severity in ("high", "medium") for risk in trial):
                        options.append((current.match_score - alt.match_score, slot, alt))
            if not options:
                repair_notes.append("Совместимой замены в бюджете с учётом полки и закреплений нет.")
                break
            _, slot, replacement = min(options, key=lambda item: item[0])
            repair_notes.append(f"Для совместимости выбран {replacement.product.name} вместо {chosen[slot].product.name}.")
            chosen[slot] = replacement

        steps: list[RoutineStep] = []
        missing_slots: list[str] = []
        src_label = price_source_label(currency)

        for slot in requested_slots:
            meta = SLOT_METADATA[slot]
            if slot in owned_by_slot:
                o = owned_by_slot[slot]
                cat_prod = self.catalog.by_id.get(o.product_id)
                limitations = (
                    []
                    if o.ingredients_known
                    else ["Состав не указан — проверка совместимости активов для этого средства не выполнялась."]
                )
                steps.append(
                    RoutineStep(
                        slot=slot,
                        slot_label=meta["label"],
                        domain=meta["domain"],
                        domain_label=DOMAIN_LABELS_RU[meta["domain"]],
                        is_core=meta["is_core"],
                        status="owned",
                        product_id=o.product_id,
                        name=o.name,
                        brand=o.brand,
                        price_usd=round(o.estimated_value_usd, 2),
                        effective_cost_usd=0.0,
                        display_price=format_amount_from_usd(0.0, currency),
                        price_source="уже на вашей полке",
                        usage_time=localize_usage_time(o.usage_time),
                        key_ingredients=list(o.key_ingredients),
                        ingredients_known=o.ingredients_known,
                        compatibility_verified=o.compatibility_verified,
                        requires_shade_match=False,
                        is_pinned=(slot in profile.pinned_slots),
                        match_score=100.0,
                        match_reasons=["Уже есть у вас — исключено из новых расходов"] + owned_spf_note(slot, o.name, profile),
                        data_limitations=limitations,
                        rationale=f"Уже на вашей полке — используется в этом шаге без повторной покупки. {o.notes}".strip(),
                        description=o.notes,
                        size_ml=cat_prod.size_ml if cat_prod else None,
                        variant_label=cat_prod.variant_label if cat_prod else "",
                        gender_focus=cat_prod.gender_focus if cat_prod else "unisex",
                        image_url=cat_prod.image_url if cat_prod else None,
                        image_source=cat_prod.image_source if cat_prod else None,
                        store_name=cat_prod.store_name if cat_prod else "",
                        product_url=cat_prod.product_url if cat_prod else None,
                        link_type=cat_prod.link_type if cat_prod else None,
                        estimated_days_supply=cat_prod.estimated_days_supply if cat_prod else None,
                        monthly_cost_usd=0.0,
                        display_monthly_cost=format_amount_from_usd(0.0, currency),
                        shelf_item_id=o.shelf_item_id,
                    )
                )
            elif slot in chosen:
                cand = chosen[slot]
                p = cand.product
                monthly = round(p.price_usd * 30.0 / max(1, p.estimated_days_supply), 2)
                steps.append(
                    RoutineStep(
                        slot=slot,
                        slot_label=meta["label"],
                        domain=meta["domain"],
                        domain_label=DOMAIN_LABELS_RU[meta["domain"]],
                        is_core=meta["is_core"],
                        status="recommended",
                        product_id=p.id,
                        name=p.name,
                        brand=p.brand,
                        price_usd=round(p.price_usd, 2),
                        effective_cost_usd=round(p.price_usd, 2),
                        display_price=format_amount_from_usd(p.price_usd, currency),
                        price_source=src_label,
                        usage_time=localize_usage_time(p.usage_time),
                        key_ingredients=list(p.key_ingredients),
                        ingredients_known=True,
                        compatibility_verified=True,
                        requires_shade_match=p.requires_shade_match,
                        is_pinned=(profile.pinned_slots.get(slot) == p.id),
                        match_score=cand.match_score,
                        match_reasons=cand.match_reasons,
                        data_limitations=cand.data_limitations,
                        rationale=self._build_rationale_ru(cand),
                        description=p.description,
                        size_ml=p.size_ml,
                        variant_label=p.variant_label,
                        gender_focus=p.gender_focus,
                        image_url=p.image_url,
                        image_source=p.image_source,
                        store_name=p.store_name,
                        product_url=p.product_url,
                        link_type=p.link_type,
                        estimated_days_supply=p.estimated_days_supply,
                        monthly_cost_usd=monthly,
                        display_monthly_cost=format_amount_from_usd(monthly, currency),
                    )
                )
            else:
                if meta["is_core"]:
                    missing_slots.append(slot)

        for o in extra_owned:
            meta = SLOT_METADATA.get(o.category, {"label": o.category, "domain": o.domain, "is_core": False})
            cat_prod = self.catalog.by_id.get(o.product_id)
            steps.append(
                RoutineStep(
                    slot=o.category,
                    slot_label=f"{meta['label']} (доп. с полки)",
                    domain=o.domain,
                    domain_label=DOMAIN_LABELS_RU.get(o.domain, o.domain),
                    is_core=False,
                    status="owned",
                    product_id=o.product_id,
                    name=o.name,
                    brand=o.brand,
                    price_usd=round(o.estimated_value_usd, 2),
                    effective_cost_usd=0.0,
                    display_price=format_amount_from_usd(0.0, currency),
                    price_source="уже на вашей полке",
                    usage_time=localize_usage_time(o.usage_time),
                    key_ingredients=list(o.key_ingredients),
                    ingredients_known=o.ingredients_known,
                    compatibility_verified=o.compatibility_verified,
                    is_pinned=False,
                    match_score=100.0,
                    match_reasons=["Дополнительное средство с вашей полки"],
                    data_limitations=(
                        []
                        if o.ingredients_known
                        else ["Состав не указан — проверка совместимости активов не выполнялась."]
                    ),
                    rationale=f"Дополнительное средство с полки (0 новых расходов). {o.notes}".strip(),
                    description=o.notes,
                    size_ml=cat_prod.size_ml if cat_prod else None,
                    variant_label=cat_prod.variant_label if cat_prod else "",
                    gender_focus=cat_prod.gender_focus if cat_prod else "unisex",
                    image_url=cat_prod.image_url if cat_prod else None,
                    image_source=cat_prod.image_source if cat_prod else None,
                    store_name=cat_prod.store_name if cat_prod else "",
                    product_url=cat_prod.product_url if cat_prod else None,
                    link_type=cat_prod.link_type if cat_prod else None,
                    monthly_cost_usd=0.0,
                    display_monthly_cost=format_amount_from_usd(0.0, currency),
                    shelf_item_id=o.shelf_item_id,
                )
            )

        total_new_spend = round(sum(s.effective_cost_usd for s in steps), 2)
        remaining = round(max(0.0, profile.budget_usd - total_new_spend), 2)
        owned_savings = round(sum(s.price_usd for s in steps if s.status == "owned"), 2)

        return OptimizationResult(
            steps=steps,
            total_new_spend_usd=total_new_spend,
            remaining_budget_usd=remaining,
            owned_savings_usd=owned_savings,
            missing_slots=missing_slots,
            repair_notes=repair_notes,
        )


def compute_budget_diff(
    previous_steps: list[RoutineStep],
    new_steps: list[RoutineStep],
    old_budget: float,
    new_budget: float,
    currency: CurrencyCode = "KZT",
) -> list[BudgetDiffItem]:
    if not previous_steps:
        return []

    prev_map = {s.slot: s for s in previous_steps if "(доп." not in s.slot_label and "(Additional Owned)" not in s.slot_label}
    new_map = {s.slot: s for s in new_steps if "(доп." not in s.slot_label and "(Additional Owned)" not in s.slot_label}
    all_slots = sorted(
        set(prev_map.keys()).union(new_map.keys()),
        key=lambda sl: SLOT_METADATA.get(sl, {"order": 99})["order"],
    )

    diffs: list[BudgetDiffItem] = []

    for slot in all_slots:
        label = SLOT_METADATA.get(slot, {"label": slot})["label"]
        old_s = prev_map.get(slot)
        new_s = new_map.get(slot)

        if old_s and new_s:
            if old_s.product_id == new_s.product_id:
                diffs.append(
                    BudgetDiffItem(
                        slot=slot,
                        slot_label=label,
                        action="kept",
                        previous_product=old_s.name,
                        previous_price_usd=old_s.effective_cost_usd,
                        new_product=new_s.name,
                        new_price_usd=new_s.effective_cost_usd,
                        price_delta_usd=0.0,
                        display_delta="0",
                        reason=(
                            "Уже есть у вас (без расходов)."
                            if new_s.status == "owned"
                            else ("Закреплено вами." if new_s.is_pinned else "Оставлено без изменений.")
                        ),
                    )
                )
            else:
                delta = round(new_s.effective_cost_usd - old_s.effective_cost_usd, 2)
                action = "downgraded" if delta < 0 else ("upgraded" if delta > 0 else "swapped")
                delta_fmt = format_amount_from_usd(abs(delta), currency)
                if delta < 0:
                    display_delta = f"−{delta_fmt}"
                    reason = f"Заменено на более доступный вариант (экономия {delta_fmt}), чтобы сохранить шаг «{label}»."
                elif delta > 0:
                    display_delta = f"+{delta_fmt}"
                    reason = f"Подобран более подходящий вариант (+{delta_fmt}) в рамках обновлённого бюджета."
                else:
                    display_delta = "0"
                    reason = "Переподобрано для лучшего баланса набора."
                diffs.append(
                    BudgetDiffItem(
                        slot=slot,
                        slot_label=label,
                        action=action,
                        previous_product=old_s.name,
                        previous_price_usd=old_s.effective_cost_usd,
                        new_product=new_s.name,
                        new_price_usd=new_s.effective_cost_usd,
                        price_delta_usd=delta,
                        display_delta=display_delta,
                        reason=reason,
                    )
                )
        elif old_s and not new_s:
            delta_fmt = format_amount_from_usd(old_s.effective_cost_usd, currency)
            step_kind = "базовый шаг" if SLOT_METADATA.get(slot, {}).get("is_core") else "дополнительный шаг"
            diffs.append(
                BudgetDiffItem(
                    slot=slot,
                    slot_label=label,
                    action="removed",
                    previous_product=old_s.name,
                    previous_price_usd=old_s.effective_cost_usd,
                    new_product=None,
                    new_price_usd=0.0,
                    price_delta_usd=round(-old_s.effective_cost_usd, 2),
                    display_delta=f"−{delta_fmt}",
                    reason=f"Временно убран {step_kind} «{label}», чтобы уложиться в бюджет {format_amount_from_usd(new_budget, currency)}.",
                )
            )
        elif new_s and not old_s:
            delta_fmt = format_amount_from_usd(new_s.effective_cost_usd, currency)
            diffs.append(
                BudgetDiffItem(
                    slot=slot,
                    slot_label=label,
                    action="added",
                    previous_product=None,
                    previous_price_usd=0.0,
                    new_product=new_s.name,
                    new_price_usd=new_s.effective_cost_usd,
                    price_delta_usd=round(new_s.effective_cost_usd, 2),
                    display_delta=f"+{delta_fmt}",
                    reason=f"Добавлен шаг «{label}» при бюджете {format_amount_from_usd(new_budget, currency)}.",
                )
            )

    return diffs
