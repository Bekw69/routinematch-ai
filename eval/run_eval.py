"""Automated Evaluation Harness: Naive Baseline vs RoutineMatch AI across 20 benchmark profiles.

Run from repository root:
    python -m eval.run_eval
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from app.ai.agent import RoutineMatchAgent
from app.ai.compatibility import CompatibilityEngine, RoutineItemRef, product_to_ref
from app.catalog import HAIRCARE_SLOTS, SKINCARE_SLOTS, SLOT_METADATA, ProductCatalog, get_catalog
from app.models import RoutineResponse, RoutineStep, UserProfile


EVAL_DIR = Path(__file__).resolve().parent


@dataclass
class CaseMetrics:
    case_id: str
    budget_ok: bool
    grounding_rate: float
    compatibility_precision: float
    goal_coverage_recall: float
    conflict_free: bool
    owned_integration_rate: float | None
    budget_shift_ok: bool | None


def run_naive_baseline(profile: UserProfile, catalog: ProductCatalog) -> tuple[list[RoutineStep], float]:
    """Simple baseline: picks highest-rated (then cheapest) item per slot up to budget without AI matching,
    avoidance filtering, conflict checking, or owned-product parsing."""
    slots: list[str] = []
    if "skincare" in profile.domains:
        slots.extend(SKINCARE_SLOTS)
    if "haircare" in profile.domains:
        slots.extend(HAIRCARE_SLOTS)

    steps: list[RoutineStep] = []
    spend = 0.0
    for slot in slots:
        meta = SLOT_METADATA[slot]
        pool = [p for p in catalog.products if p.category == slot]
        pool.sort(key=lambda p: (-p.rating, p.price_usd))
        for p in pool:
            if spend + p.price_usd <= profile.budget_usd + 1e-6:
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
                        price_usd=p.price_usd,
                        effective_cost_usd=p.price_usd,
                        usage_time=p.usage_time,
                        key_ingredients=list(p.key_ingredients),
                        match_score=0.0,
                        rationale="Baseline highest-rated item within remaining budget.",
                    )
                )
                spend = round(spend + p.price_usd, 2)
                break
    return steps, spend


def _effective_avoidances(profile: UserProfile) -> set[str]:
    av = set(profile.avoidances)
    low = (profile.concerns_text or "").lower()
    if "pregnan" in low:
        av.add("pregnancy_unsafe")
    if "no fragrance" in low or "fragrance-free" in low or "fragrance free" in low:
        av.add("fragrance_sensitive")
    if "sulfate-free" in low or "sulfate free" in low:
        av.add("sulfate_sensitive")
    if "fungal acne" in low:
        av.add("fungal_acne")
    return av


def evaluate_steps(
    case: dict,
    profile: UserProfile,
    steps: list[RoutineStep],
    total_spend: float,
    catalog: ProductCatalog,
    compat: CompatibilityEngine,
    shift_result: tuple[list[RoutineStep], float] | None = None,
) -> CaseMetrics:
    # 1. Budget compliance
    budget_ok = total_spend <= profile.budget_usd + 1e-6

    # 2. Catalog grounding
    rec_steps = [s for s in steps if s.status == "recommended"]
    if rec_steps:
        grounded = sum(
            1
            for s in rec_steps
            if s.product_id in catalog.by_id and abs(catalog.by_id[s.product_id].price_usd - s.effective_cost_usd) < 1e-6
        )
        grounding_rate = grounded / len(rec_steps)
    else:
        grounding_rate = 1.0

    # 3. Profile compatibility & avoidance precision
    avoid_set = _effective_avoidances(profile)
    avoid_ing_map = catalog.rules.get("avoidance_ingredient_map", {})
    forbidden_ings: set[str] = set()
    for flag in avoid_set:
        forbidden_ings.update(avoid_ing_map.get(flag, []))

    hair_traits = set(profile.hair_traits)
    if profile.hair_type:
        hair_traits.add(profile.hair_type)

    if rec_steps:
        compat_hits = 0
        for s in rec_steps:
            p = catalog.by_id.get(s.product_id)
            if not p:
                continue
            violates_avoid = bool(avoid_set.intersection(p.avoid_for) or forbidden_ings.intersection(p.key_ingredients))
            if violates_avoid:
                continue
            if p.domain == "skincare":
                type_ok = (not profile.skin_type) or (profile.skin_type in p.suitable_skin_types) or ("normal" in p.suitable_skin_types)
            else:
                type_ok = (not hair_traits) or bool(hair_traits.intersection(p.suitable_hair_types))
            if type_ok:
                compat_hits += 1
        compatibility_precision = compat_hits / len(rec_steps)
    else:
        compatibility_precision = 1.0

    # 4. Goal coverage recall
    ingredient_goal_map = {
        "retinol": ["anti_aging", "acne_control"],
        "vitamin_c": ["brightening", "anti_aging"],
        "niacinamide": ["oil_control", "pore_refining", "brightening"],
        "salicylic_acid": ["acne_control", "pore_refining", "oil_control"],
        "benzoyl_peroxide": ["acne_control"],
        "aha_glycolic": ["brightening", "anti_aging"],
        "hyaluronic_acid": ["hydration"],
        "ceramides": ["barrier_repair", "hydration"],
        "azelaic_acid": ["brightening", "acne_control", "soothing"],
        "centella_asiatica": ["soothing", "barrier_repair"],
        "ketoconazole": ["dandruff_control", "scalp_health"],
        "bond_repair": ["damage_repair", "frizz_control"],
    }
    requested_goals = set(profile.skincare_goals + profile.haircare_goals)
    if requested_goals:
        covered_goals: set[str] = set()
        for s in steps:
            if s.product_id in catalog.by_id:
                covered_goals.update(catalog.by_id[s.product_id].target_goals)
            else:
                for ing in s.key_ingredients:
                    covered_goals.update(ingredient_goal_map.get(ing, []))
        goal_coverage_recall = len(requested_goals.intersection(covered_goals)) / len(requested_goals)
    else:
        goal_coverage_recall = 1.0

    # 5. Ingredient safety (zero unresolved high-severity conflicts, including against owned products!)
    resolved_owned, _ = catalog.resolve_owned_products(profile.owned_products, currency=profile.currency)
    refs: list[RoutineItemRef] = []
    seen_ids: set[str] = set()
    for s in steps:
        seen_ids.add(s.product_id)
        if s.product_id in catalog.by_id:
            refs.append(product_to_ref(catalog.by_id[s.product_id]))
        else:
            refs.append(
                RoutineItemRef(
                    product_id=s.product_id,
                    name=s.name,
                    domain=s.domain,
                    category=s.slot,
                    usage_time=s.usage_time,
                    key_ingredients=list(s.key_ingredients),
                    is_owned=(s.status == "owned"),
                )
            )
    # Include owned products even if baseline ignored them, because the user actually owns/uses them!
    for o in resolved_owned:
        if o.product_id not in seen_ids:
            refs.append(
                RoutineItemRef(
                    product_id=o.product_id,
                    name=o.name,
                    domain=o.domain,
                    category=o.category,
                    usage_time=o.usage_time,
                    key_ingredients=list(o.key_ingredients),
                    is_owned=True,
                )
            )
    conflicts, _, _ = compat.evaluate_routine(refs)
    conflict_free = not any(c.severity == "high" for c in conflicts)

    # 6. Owned-product integration rate
    owned_integration_rate: float | None = None
    if resolved_owned:
        reused = 0
        for o in resolved_owned:
            matching_owned_step = [
                s for s in steps if s.status == "owned" and s.slot == o.category and s.effective_cost_usd == 0.0
            ]
            duplicate_bought = [s for s in steps if s.status == "recommended" and s.slot == o.category]
            if matching_owned_step and not duplicate_bought:
                reused += 1
        owned_integration_rate = reused / len(resolved_owned)

    # 7. Budget-shift adaptation
    budget_shift_ok: bool | None = None
    if shift_result is not None and "shift_budget_usd" in case:
        shift_steps, shift_spend = shift_result
        shift_budget = float(case["shift_budget_usd"])
        budget_shift_ok = (
            shift_spend <= shift_budget + 1e-6
            and shift_spend <= total_spend + 1e-6
            and len(shift_steps) >= 1
        )

    return CaseMetrics(
        case_id=case["id"],
        budget_ok=budget_ok,
        grounding_rate=grounding_rate,
        compatibility_precision=compatibility_precision,
        goal_coverage_recall=goal_coverage_recall,
        conflict_free=conflict_free,
        owned_integration_rate=owned_integration_rate,
        budget_shift_ok=budget_shift_ok,
    )


def aggregate_metrics(results: list[CaseMetrics]) -> dict[str, float]:
    n = len(results)
    owned_vals = [r.owned_integration_rate for r in results if r.owned_integration_rate is not None]
    shift_vals = [1.0 if r.budget_shift_ok else 0.0 for r in results if r.budget_shift_ok is not None]
    return {
        "budget_compliance": 100.0 * sum(1 for r in results if r.budget_ok) / n,
        "catalog_grounding": 100.0 * sum(r.grounding_rate for r in results) / n,
        "profile_compatibility": 100.0 * sum(r.compatibility_precision for r in results) / n,
        "goal_coverage_recall": 100.0 * sum(r.goal_coverage_recall for r in results) / n,
        "ingredient_safety": 100.0 * sum(1 for r in results if r.conflict_free) / n,
        "owned_integration": 100.0 * (sum(owned_vals) / len(owned_vals)) if owned_vals else 100.0,
        "budget_shift_adaptation": 100.0 * (sum(shift_vals) / len(shift_vals)) if shift_vals else 100.0,
    }


def run_benchmark(save_markdown: bool = True) -> dict[str, dict[str, float]]:
    catalog = get_catalog()
    compat = CompatibilityEngine(catalog)
    agent = RoutineMatchAgent(catalog)

    with (EVAL_DIR / "test_cases.json").open("r", encoding="utf-8") as f:
        cases = json.load(f)

    baseline_metrics: list[CaseMetrics] = []
    ai_metrics: list[CaseMetrics] = []

    for case in cases:
        profile = UserProfile(**case["profile"], ai_mode="local")

        # Baseline
        b_steps, b_spend = run_naive_baseline(profile, catalog)
        b_shift = None
        if "shift_budget_usd" in case:
            shift_prof = profile.model_copy(update={"budget_usd": float(case["shift_budget_usd"])})
            b_shift = run_naive_baseline(shift_prof, catalog)
        baseline_metrics.append(evaluate_steps(case, profile, b_steps, b_spend, catalog, compat, b_shift))

        # RoutineMatch AI
        ai_res: RoutineResponse = agent.build_routine(profile)
        ai_shift = None
        if "shift_budget_usd" in case:
            shift_prof = profile.model_copy(update={"budget_usd": float(case["shift_budget_usd"])})
            shift_resp = agent.build_routine(
                shift_prof,
                previous_steps=ai_res.steps,
                previous_budget_usd=profile.budget_usd,
                force_fast_local=True,
            )
            ai_shift = (shift_resp.steps, shift_resp.total_new_spend_usd)
        ai_metrics.append(
            evaluate_steps(case, profile, ai_res.steps, ai_res.total_new_spend_usd, catalog, compat, ai_shift)
        )

    b_agg = aggregate_metrics(baseline_metrics)
    a_agg = aggregate_metrics(ai_metrics)

    rows = [
        ("Budget Compliance Rate", "budget_compliance"),
        ("Catalog Grounding Rate", "catalog_grounding"),
        ("Profile & Avoidance Precision", "profile_compatibility"),
        ("Goal Coverage Recall", "goal_coverage_recall"),
        ("Ingredient Safety Rate (0 High Conflicts)", "ingredient_safety"),
        ("Owned-Product Integration Rate ($0 Reuse)", "owned_integration"),
        ("Budget-Shift Adaptation Rate", "budget_shift_adaptation"),
    ]

    md_lines = [
        "# Evaluation Results — RoutineMatch AI vs. Naive Baseline",
        "",
        f"Evaluated on **{len(cases)} benchmark profiles** (`eval/test_cases.json`), including owned catalog & custom products, allergy/pregnancy constraints, retinol/acid conflict traps, free-text semantic queries, and dynamic budget shifts.",
        "",
        "| Metric | Naive Baseline | RoutineMatch AI | Delta |",
        "|---|---:|---:|---:|",
    ]
    for label, key in rows:
        bv = b_agg[key]
        av = a_agg[key]
        delta = av - bv
        sign = "+" if delta >= 0 else ""
        md_lines.append(f"| {label} | {bv:.1f}% | **{av:.1f}%** | {sign}{delta:.1f}% |")

    md_lines.extend(
        [
            "",
            "## Per-Case Diagnostic Breakdown (RoutineMatch AI)",
            "",
            "| Case | Budget OK | Compatibility | Goal Recall | Conflict-Free | Owned Reuse | Budget Shift |",
            "|---|:---:|---:|---:|:---:|---:|:---:|",
        ]
    )
    for case, m in zip(cases, ai_metrics):
        owned_str = f"{m.owned_integration_rate * 100:.0f}%" if m.owned_integration_rate is not None else "—"
        shift_str = ("PASS" if m.budget_shift_ok else "FAIL") if m.budget_shift_ok is not None else "—"
        md_lines.append(
            f"| `{case['id']}` {case['name']} | {'PASS' if m.budget_ok else 'FAIL'} | {m.compatibility_precision * 100:.0f}% | {m.goal_coverage_recall * 100:.0f}% | {'PASS' if m.conflict_free else 'FAIL'} | {owned_str} | {shift_str} |"
        )

    report = "\n".join(md_lines) + "\n"
    if save_markdown:
        (EVAL_DIR / "results.md").write_text(report, encoding="utf-8")

    print(report)
    return {"baseline": b_agg, "routinematch_ai": a_agg}


if __name__ == "__main__":
    run_benchmark(save_markdown=True)
