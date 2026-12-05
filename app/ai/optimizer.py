"""Exact Dynamic Programming MCKP Budget Optimizer & Budget-Change Diff Engine."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from app.ai.compatibility import CompatibilityEngine, RoutineItemRef, owned_to_ref, product_to_ref
from app.ai.retriever import HybridRetriever, ScoredCandidate
from app.catalog import HAIRCARE_SLOTS, SKINCARE_SLOTS, SLOT_METADATA, ProductCatalog
from app.models import BudgetDiffItem, ResolvedOwnedProduct, RoutineStep, UserProfile


# Quantize dollars to $0.50 increments so prices like $6.50, $8.50, $9.50 are exact in DP
PRICE_UNITS_PER_DOLLAR = 2

# Priority bonuses ensure core essentials are filled before optional upgrades
CORE_SLOT_PRIORITY_BONUS: dict[str, float] = {
    "cleanser": 220.0,
    "moisturizer": 215.0,
    "sunscreen": 205.0,
    "shampoo": 200.0,
    "conditioner": 185.0,
}

OPTIONAL_SLOT_BASE_BONUS: dict[str, float] = {
    "serum_treatment": 65.0,
    "hair_treatment": 55.0,
    "toner_exfoliant": 42.0,
}

# Goals that strongly justify allocating budget to optional targeted treatments
GOAL_SLOT_BOOST: dict[str, set[str]] = {
    "serum_treatment": {"acne_control", "anti_aging", "brightening", "pore_refining", "soothing", "hydration"},
    "toner_exfoliant": {"pore_refining", "brightening", "soothing", "hydration"},
    "hair_treatment": {"damage_repair", "hair_growth", "curl_definition", "frizz_control", "dandruff_control"},
}


@dataclass
class OptimizationResult:
    steps: list[RoutineStep]
    total_new_spend_usd: float
    remaining_budget_usd: float
    owned_savings_usd: float
    missing_slots: list[str] = field(default_factory=list)
    repair_notes: list[str] = field(default_factory=list)


class BudgetOptimizer:
    """Solves conflict-aware routine construction under exact budget constraints via MCKP DP."""

    def __init__(
        self,
        catalog: ProductCatalog,
        retriever: HybridRetriever,
        compatibility: CompatibilityEngine,
    ):
        self.catalog = catalog
        self.retriever = retriever
        self.compatibility = compatibility

    def _requested_slots(self, profile: UserProfile) -> list[str]:
        slots: list[str] = []
        if "skincare" in profile.domains:
            slots.extend(SKINCARE_SLOTS)
        if "haircare" in profile.domains:
            slots.extend(HAIRCARE_SLOTS)
        return slots

    def _slot_utility_bonus(self, slot: str, profile: UserProfile) -> float:
        if slot in CORE_SLOT_PRIORITY_BONUS:
            return CORE_SLOT_PRIORITY_BONUS[slot]
        bonus = OPTIONAL_SLOT_BASE_BONUS.get(slot, 35.0)
        all_goals = set(profile.skincare_goals + profile.haircare_goals)
        if all_goals.intersection(GOAL_SLOT_BOOST.get(slot, set())):
            bonus += 18.0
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

        for slot in slots_to_buy:
            meta = SLOT_METADATA[slot]
            ranked = self.retriever.retrieve(
                profile=profile,
                owned_products=owned_products,
                domain=meta["domain"],
                category=slot,
                max_price=profile.budget_usd,
                top_k=12,
            )
            if restricted_ids is not None:
                filtered_by_ids = [c for c in ranked if c.product.id in restricted_ids]
                if filtered_by_ids:
                    ranked = filtered_by_ids

            # Filter out candidates that have a HIGH-severity conflict with any already-owned item
            safe_ranked: list[ScoredCandidate] = []
            for cand in ranked:
                ref = product_to_ref(cand.product)
                if not self.compatibility.has_high_conflict_with_any(ref, owned_refs):
                    safe_ranked.append(cand)

            # Keep top 8 safe candidates (fallback to unfiltered only if every single candidate conflicted)
            candidates_by_slot[slot] = (safe_ranked or ranked)[:8]

        return candidates_by_slot

    def _solve_mckp_dp(
        self,
        slots_to_buy: list[str],
        candidates_by_slot: dict[str, list[ScoredCandidate]],
        profile: UserProfile,
        budget_usd: float,
    ) -> dict[str, ScoredCandidate]:
        """Exact Dynamic Programming solver for Multiple-Choice Knapsack over routine slots."""
        max_units = max(0, int(round(budget_usd * PRICE_UNITS_PER_DOLLAR)))
        if max_units == 0 or not slots_to_buy:
            return {}

        # dp[cost_units] = (best_utility, chosen_mapping)
        # Keep only reachable states in a dict for speed and clarity
        dp: dict[int, tuple[float, dict[str, ScoredCandidate]]] = {0: (0.0, {})}

        for slot in slots_to_buy:
            cands = candidates_by_slot.get(slot, [])
            slot_bonus = self._slot_utility_bonus(slot, profile)
            next_dp: dict[int, tuple[float, dict[str, ScoredCandidate]]] = {}

            # Option 0: skip this slot (allows tight budgets to stay feasible and drop optional slots first)
            for cost, (util, choice_map) in dp.items():
                if cost not in next_dp or util > next_dp[cost][0]:
                    next_dp[cost] = (util, choice_map)

            # Option 1..k: pick candidate c for this slot
            for cand in cands:
                c_units = int(round(cand.product.price_usd * PRICE_UNITS_PER_DOLLAR))
                if c_units > max_units:
                    continue
                # Slight value-efficiency tiebreaker so equal match_score favors better price/supply
                value_tiebreak = max(0.0, 2.5 - 0.04 * cand.product.price_usd)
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

            # Prune strictly dominated states (higher cost with <= utility)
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
    ) -> tuple[dict[str, ScoredCandidate], list[str]]:
        """Resolve any remaining pairwise HIGH-severity conflicts across chosen + owned items."""
        notes: list[str] = []
        owned_refs = [owned_to_ref(o) for o in owned_products]
        result = dict(chosen)

        # Priority order for keeping items (core > serum > hair_treatment > toner_exfoliant)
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
            # Find which chosen slots participate in this conflict
            involved_slots = [
                slot for slot, cand in result.items() if cand.product.name in target_conflict.products
            ]
            if not involved_slots:
                break

            # Replace the lower-priority slot (e.g., swap exfoliating toner before retinol serum or cleanser)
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
                if alt.product.id == old_cand.product.id:
                    continue
                if alt.product.price_usd > max_allowed_price:
                    continue
                if not self.compatibility.has_high_conflict_with_any(product_to_ref(alt.product), other_refs):
                    replacement = alt
                    break

            if replacement:
                result[slot_to_fix] = replacement
                notes.append(
                    f"Auto-resolved '{target_conflict.title}' by swapping {old_cand.product.name} -> {replacement.product.name}."
                )
            else:
                # If optional slot has no safe replacement, drop it rather than risking barrier injury
                if not SLOT_METADATA[slot_to_fix]["is_core"]:
                    del result[slot_to_fix]
                    notes.append(
                        f"Auto-resolved '{target_conflict.title}' by removing optional {old_cand.product.name} to protect your skin barrier."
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
        """Set-cover refinement: if any requested user goal is still uncovered, swap in a
        conflict-free, budget-feasible candidate that closes the gap without breaking core quality."""
        requested = set(profile.skincare_goals + profile.haircare_goals)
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
                other_goals = set()
                for s2, c2 in result.items():
                    if s2 != slot:
                        other_goals.update(c2.product.target_goals)
                for o in owned_products:
                    if o.product_id in self.catalog.by_id:
                        other_goals.update(self.catalog.by_id[o.product_id].target_goals)

                # Goals uniquely provided by old_cand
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
                    # Preserve strong match quality (avoid extreme degradation)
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
    def _build_rationale(cand: ScoredCandidate, profile: UserProfile) -> str:
        p = cand.product
        parts: list[str] = []
        if cand.matched_traits:
            traits_fmt = ", ".join(t.replace("_", " ") for t in cand.matched_traits)
            parts.append(f"Formulated for {traits_fmt}")
        elif p.domain == "skincare" and profile.skin_type:
            parts.append(f"Compatible with {profile.skin_type.replace('_', ' ')} skin")

        if cand.matched_goals:
            goals_fmt = ", ".join(g.replace("_", " ") for g in cand.matched_goals[:3])
            parts.append(f"targets {goals_fmt}")

        if p.key_ingredients:
            ings_fmt = ", ".join(i.replace("_", " ") for i in p.key_ingredients[:3])
            parts.append(f"key actives: {ings_fmt}")

        if not parts:
            return p.description
        return "; ".join(parts).capitalize() + "."

    def optimize(
        self,
        profile: UserProfile,
        owned_products: list[ResolvedOwnedProduct],
        restricted_ids: Optional[set[str]] = None,
    ) -> OptimizationResult:
        requested_slots = self._requested_slots(profile)

        # Map owned products to their slots (only for active domains)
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

        chosen, repair_notes = self._repair_conflicts(
            chosen=chosen,
            owned_products=owned_products,
            candidates_by_slot=candidates_by_slot,
            budget_usd=profile.budget_usd,
        )

        chosen = self._improve_goal_coverage(
            chosen=chosen,
            owned_products=owned_products,
            candidates_by_slot=candidates_by_slot,
            profile=profile,
        )

        # Assemble ordered RoutineStep list
        steps: list[RoutineStep] = []
        missing_slots: list[str] = []

        for slot in requested_slots:
            meta = SLOT_METADATA[slot]
            if slot in owned_by_slot:
                o = owned_by_slot[slot]
                steps.append(
                    RoutineStep(
                        slot=slot,
                        slot_label=meta["label"],
                        domain=meta["domain"],
                        is_core=meta["is_core"],
                        status="owned",
                        product_id=o.product_id,
                        name=o.name,
                        brand=o.brand,
                        price_usd=round(o.estimated_value_usd, 2),
                        effective_cost_usd=0.0,
                        usage_time=o.usage_time,
                        key_ingredients=list(o.key_ingredients),
                        match_score=100.0,
                        rationale=f"Already owned — kept in your routine at $0 new spend so budget goes toward missing steps. {o.notes}".strip(),
                        estimated_days_supply=None,
                        monthly_cost_usd=0.0,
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
                        is_core=meta["is_core"],
                        status="recommended",
                        product_id=p.id,
                        name=p.name,
                        brand=p.brand,
                        price_usd=round(p.price_usd, 2),
                        effective_cost_usd=round(p.price_usd, 2),
                        usage_time=p.usage_time,
                        key_ingredients=list(p.key_ingredients),
                        match_score=cand.match_score,
                        rationale=self._build_rationale(cand, profile),
                        estimated_days_supply=p.estimated_days_supply,
                        monthly_cost_usd=monthly,
                    )
                )
            else:
                if meta["is_core"]:
                    missing_slots.append(slot)

        # Include any extra owned products (e.g., user owns two serums) so they stay visible and tracked
        for o in extra_owned:
            meta = SLOT_METADATA.get(o.category, {"label": o.category, "domain": o.domain, "is_core": False})
            steps.append(
                RoutineStep(
                    slot=o.category,
                    slot_label=f"{meta['label']} (Additional Owned)",
                    domain=o.domain,
                    is_core=False,
                    status="owned",
                    product_id=o.product_id,
                    name=o.name,
                    brand=o.brand,
                    price_usd=round(o.estimated_value_usd, 2),
                    effective_cost_usd=0.0,
                    usage_time=o.usage_time,
                    key_ingredients=list(o.key_ingredients),
                    match_score=100.0,
                    rationale=f"Additional owned product integrated at $0 cost. {o.notes}".strip(),
                    estimated_days_supply=None,
                    monthly_cost_usd=0.0,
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
) -> list[BudgetDiffItem]:
    """Generate human-readable slot-by-slot diff after budget rebalancing."""
    if not previous_steps:
        return []

    prev_map = {s.slot: s for s in previous_steps if not s.slot_label.endswith("(Additional Owned)")}
    new_map = {s.slot: s for s in new_steps if not s.slot_label.endswith("(Additional Owned)")}
    all_slots = sorted(
        set(prev_map.keys()).union(new_map.keys()),
        key=lambda sl: SLOT_METADATA.get(sl, {"order": 99})["order"],
    )

    diffs: list[BudgetDiffItem] = []
    direction = "tighter" if new_budget < old_budget else "higher"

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
                        reason="Already optimal for the updated budget."
                        if new_s.status == "recommended"
                        else "Owned product stays integrated at $0.",
                    )
                )
            else:
                delta = round(new_s.effective_cost_usd - old_s.effective_cost_usd, 2)
                action = "downgraded" if delta < 0 else ("upgraded" if delta > 0 else "swapped")
                if delta < 0:
                    reason = f"Swapped to a budget-friendly match to save ${abs(delta):.2f} while preserving your {label.lower()} step."
                elif delta > 0:
                    reason = f"Upgraded with your {direction} budget (+${delta:.2f}) for stronger ingredient/goal fit."
                else:
                    reason = "Re-selected for optimal overall routine synergy."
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
                        reason=reason,
                    )
                )
        elif old_s and not new_s:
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
                    reason=f"Trimmed optional {label.lower()} to protect essential core steps under the ${new_budget:.0f} budget.",
                )
            )
        elif new_s and not old_s:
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
                    reason=f"Unlocked {label.lower()} with the expanded ${new_budget:.0f} budget.",
                )
            )

    return diffs
