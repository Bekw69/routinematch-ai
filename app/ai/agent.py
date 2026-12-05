"""Tool-Using RoutineMatch AI Agent Loop (OpenAI-compatible LLM + Local Hybrid RAG Fallback)."""

from __future__ import annotations

import json
import time
from typing import Any, Optional

import httpx

from app.ai.compatibility import CompatibilityEngine, RoutineItemRef, owned_to_ref, product_to_ref
from app.ai.optimizer import BudgetOptimizer, OptimizationResult, compute_budget_diff
from app.ai.retriever import HybridRetriever
from app.catalog import SLOT_METADATA, ProductCatalog
from app.config import settings
from app.models import (
    BudgetDiffItem,
    IngredientInteraction,
    ResolvedOwnedProduct,
    RoutineResponse,
    RoutineSchedule,
    RoutineStep,
    ScheduleItem,
    ToolTraceEntry,
    UserProfile,
)


AGENT_TOOL_SCHEMAS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "analyze_owned_products",
            "description": "Resolve the user's already-owned products (catalog IDs or custom names) into routine slots and active ingredients so they are reused at $0 cost and checked for conflicts.",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_catalog",
            "description": "Run Hybrid Semantic RAG search over the verified skincare & haircare catalog for a given domain, category, and optional natural-language concern query.",
            "parameters": {
                "type": "object",
                "properties": {
                    "domain": {"type": "string", "enum": ["skincare", "haircare"]},
                    "category": {"type": "string"},
                    "query": {"type": "string"},
                    "max_price": {"type": "number"},
                    "top_k": {"type": "integer", "default": 5},
                },
                "required": ["domain"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "optimize_routine_budget",
            "description": "Run the exact Dynamic Programming MCKP solver to assemble a conflict-free routine strictly within the user's remaining budget while keeping owned products at $0.",
            "parameters": {
                "type": "object",
                "properties": {
                    "budget_usd": {"type": "number"},
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "check_ingredient_interactions",
            "description": "Inspect the selected routine (recommended + owned products) for dermatological/trichological conflicts, synergies, and clinical usage guidance.",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
]

SYSTEM_PROMPT = """You are RoutineMatch AI, an evidence-based dermatology & trichology routine architect.
You MUST use the provided tools to:
1. Call `analyze_owned_products` to account for items the user already owns ($0 spend).
2. Call `search_catalog` as needed to inspect matching skincare/haircare candidates.
3. Call `optimize_routine_budget` to compute the verified, budget-compliant routine.
4. Call `check_ingredient_interactions` to audit conflicts and synergies.

STRICT RULES:
- Never invent product names, IDs, or prices outside tool outputs.
- After calling `optimize_routine_budget` and `check_ingredient_interactions`, reply ONLY with valid JSON:
  {
    "summary": "2-3 concise sentences explaining the routine strategy, budget usage, owned items, and key actives.",
    "rationales": {
      "<product_id>": "1 concise sentence explaining why this product fits this user's profile and routine."
    }
  }
"""


def _build_schedule(steps: list[RoutineStep]) -> RoutineSchedule:
    am_steps: list[ScheduleItem] = []
    pm_steps: list[ScheduleItem] = []
    hair_steps: list[ScheduleItem] = []

    skincare_order = {"cleanser": 1, "toner_exfoliant": 2, "serum_treatment": 3, "moisturizer": 4, "sunscreen": 5}
    hair_order = {"shampoo": 1, "conditioner": 2, "hair_treatment": 3}

    skincare = sorted([s for s in steps if s.domain == "skincare"], key=lambda s: skincare_order.get(s.slot, 9))
    haircare = sorted([s for s in steps if s.domain == "haircare"], key=lambda s: hair_order.get(s.slot, 9))

    am_idx = 1
    pm_idx = 1
    for s in skincare:
        u = s.usage_time.upper()
        in_am = "AM" in u or s.slot == "sunscreen"
        in_pm = "PM" in u and s.slot != "sunscreen"
        if not in_am and not in_pm:
            in_am = True
            in_pm = True

        if in_am:
            am_steps.append(
                ScheduleItem(
                    order=am_idx,
                    slot_label=s.slot_label,
                    product_name=s.name,
                    status=s.status,
                    usage_note=s.usage_time,
                )
            )
            am_idx += 1
        if in_pm:
            pm_steps.append(
                ScheduleItem(
                    order=pm_idx,
                    slot_label=s.slot_label,
                    product_name=s.name,
                    status=s.status,
                    usage_note=s.usage_time,
                )
            )
            pm_idx += 1

    for idx, s in enumerate(haircare, start=1):
        hair_steps.append(
            ScheduleItem(
                order=idx,
                slot_label=s.slot_label,
                product_name=s.name,
                status=s.status,
                usage_note=s.usage_time,
            )
        )

    return RoutineSchedule(am=am_steps, pm=pm_steps, haircare=hair_steps)


def _steps_to_refs(steps: list[RoutineStep], catalog: ProductCatalog) -> list[RoutineItemRef]:
    refs: list[RoutineItemRef] = []
    for s in steps:
        if s.status == "recommended" and s.product_id in catalog.by_id:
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
    return refs


class RoutineMatchAgent:
    """Orchestrates Hybrid RAG, Ingredient Compatibility, and MCKP Budget Optimization."""

    def __init__(self, catalog: ProductCatalog):
        self.catalog = catalog
        self.retriever = HybridRetriever(catalog)
        self.compatibility = CompatibilityEngine(catalog)
        self.optimizer = BudgetOptimizer(catalog, self.retriever, self.compatibility)

    def _should_use_llm(self, profile: UserProfile) -> bool:
        mode = profile.ai_mode if profile.ai_mode != "auto" else settings.routinematch_ai_mode
        if mode == "local":
            return False
        if mode == "llm":
            return settings.llm_configured
        return settings.llm_configured

    def _build_local_summary(
        self,
        profile: UserProfile,
        opt: OptimizationResult,
        synergies: list[IngredientInteraction],
        conflicts: list[IngredientInteraction],
        budget_diff: list[BudgetDiffItem],
    ) -> str:
        rec_count = sum(1 for s in opt.steps if s.status == "recommended")
        owned_count = sum(1 for s in opt.steps if s.status == "owned")
        domains_str = " & ".join(profile.domains)

        parts: list[str] = [
            f"Built a {len(opt.steps)}-step {domains_str} routine ({rec_count} new, {owned_count} owned) for ${opt.total_new_spend_usd:.2f} out of your ${profile.budget_usd:.2f} budget (${opt.remaining_budget_usd:.2f} remaining)."
        ]
        if owned_count > 0:
            parts.append(f"Reusing your owned items saved an estimated ${opt.owned_savings_usd:.2f} and directed funds to missing slots.")
        if synergies:
            top_syn = synergies[0].title
            parts.append(f"Includes key ingredient synergy: {top_syn}.")
        if conflicts:
            parts.append(f"Flagged {len(conflicts)} ingredient interaction notice(s) — check schedule tips below.")
        if opt.missing_slots:
            missing_labels = ", ".join(SLOT_METADATA[s]["label"] for s in opt.missing_slots if s in SLOT_METADATA)
            parts.append(f"Under this tight budget, essential slot(s) still open: {missing_labels}.")
        if budget_diff:
            changed = sum(1 for d in budget_diff if d.action != "kept")
            if changed:
                parts.append(f"Rebalanced {changed} routine slot(s) smoothly for the updated budget.")
        return " ".join(parts)

    def _execute_tool(
        self,
        tool_name: str,
        args: dict[str, Any],
        state: dict[str, Any],
        profile: UserProfile,
        trace: list[ToolTraceEntry],
    ) -> dict[str, Any]:
        t0 = time.perf_counter()

        if tool_name == "analyze_owned_products":
            resolved: list[ResolvedOwnedProduct] = self.catalog.resolve_owned_products(profile.owned_products)
            state["owned"] = resolved
            result = {
                "count": len(resolved),
                "owned_products": [o.model_dump() for o in resolved],
            }
            summary = f"Resolved {len(resolved)} owned product(s) across {len({o.category for o in resolved})} slot(s)."

        elif tool_name == "search_catalog":
            owned = state.get("owned", [])
            domain = args.get("domain")
            category = args.get("category")
            query = args.get("query", "")
            max_price = args.get("max_price", profile.budget_usd)
            top_k = min(int(args.get("top_k", 5)), 10)
            cands = self.retriever.retrieve(
                profile=profile,
                owned_products=owned,
                domain=domain,
                category=category,
                max_price=max_price,
                extra_query=query,
                top_k=top_k,
            )
            result = {
                "matches": [
                    {
                        "id": c.product.id,
                        "name": c.product.name,
                        "category": c.product.category,
                        "price_usd": c.product.price_usd,
                        "match_score": c.match_score,
                        "key_ingredients": c.product.key_ingredients,
                        "matched_goals": c.matched_goals,
                    }
                    for c in cands
                ]
            }
            top_name = cands[0].product.name if cands else "none"
            summary = f"Retrieved {len(cands)} candidates for {domain}/{category or 'all'} (top: {top_name})."

        elif tool_name == "optimize_routine_budget":
            owned = state.get("owned")
            if owned is None:
                owned = self.catalog.resolve_owned_products(profile.owned_products)
                state["owned"] = owned
            effective_profile = profile
            if "budget_usd" in args and args["budget_usd"] is not None:
                effective_profile = profile.model_copy(update={"budget_usd": float(args["budget_usd"])})
            opt = self.optimizer.optimize(effective_profile, owned)
            state["opt"] = opt
            result = {
                "budget_usd": effective_profile.budget_usd,
                "total_new_spend_usd": opt.total_new_spend_usd,
                "remaining_budget_usd": opt.remaining_budget_usd,
                "owned_savings_usd": opt.owned_savings_usd,
                "missing_slots": opt.missing_slots,
                "repair_notes": opt.repair_notes,
                "steps": [
                    {
                        "slot": s.slot,
                        "status": s.status,
                        "product_id": s.product_id,
                        "name": s.name,
                        "effective_cost_usd": s.effective_cost_usd,
                        "match_score": s.match_score,
                        "key_ingredients": s.key_ingredients,
                    }
                    for s in opt.steps
                ],
            }
            summary = (
                f"MCKP solved {len(opt.steps)} steps spending ${opt.total_new_spend_usd:.2f} / ${effective_profile.budget_usd:.2f}"
                + (f" ({len(opt.repair_notes)} conflict repair(s))" if opt.repair_notes else "")
                + "."
            )

        elif tool_name == "check_ingredient_interactions":
            opt = state.get("opt")
            if opt is None:
                owned = state.get("owned") or self.catalog.resolve_owned_products(profile.owned_products)
                state["owned"] = owned
                opt = self.optimizer.optimize(profile, owned)
                state["opt"] = opt
            refs = _steps_to_refs(opt.steps, self.catalog)
            conflicts, synergies, warnings = self.compatibility.evaluate_routine(refs)
            state["conflicts"] = conflicts
            state["synergies"] = synergies
            state["warnings"] = warnings
            result = {
                "conflicts": [c.model_dump() for c in conflicts],
                "synergies": [s.model_dump() for s in synergies],
                "warnings": warnings,
            }
            summary = f"Audited {len(refs)} items: {len(conflicts)} conflict(s), {len(synergies)} synergy pair(s)."

        else:
            result = {"error": f"Unknown tool: {tool_name}"}
            summary = f"Rejected unknown tool '{tool_name}'."

        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        trace.append(
            ToolTraceEntry(
                step=len(trace) + 1,
                tool_name=tool_name,
                arguments=args,
                summary=summary,
                duration_ms=elapsed_ms,
            )
        )
        return result

    def _run_llm_loop(
        self,
        profile: UserProfile,
        state: dict[str, Any],
        trace: list[ToolTraceEntry],
    ) -> Optional[dict[str, Any]]:
        """Execute multi-turn OpenAI-compatible tool-calling loop."""
        url = settings.llm_base_url.rstrip("/") + "/chat/completions"
        headers = {
            "Authorization": f"Bearer {settings.llm_api_key}",
            "Content-Type": "application/json",
        }
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {
                "role": "user",
                "content": f"Build a personalized routine for this user profile:\n{profile.model_dump_json(indent=2)}",
            },
        ]

        with httpx.Client(timeout=settings.llm_timeout_seconds) as client:
            for _ in range(6):
                payload = {
                    "model": settings.llm_model,
                    "messages": messages,
                    "tools": AGENT_TOOL_SCHEMAS,
                    "tool_choice": "auto",
                    "temperature": 0.2,
                }
                resp = client.post(url, headers=headers, json=payload)
                resp.raise_for_status()
                data = resp.json()
                choice = data["choices"][0]["message"]
                messages.append(choice)

                tool_calls = choice.get("tool_calls") or []
                if not tool_calls:
                    content = (choice.get("content") or "").strip()
                    if content.startswith("```"):
                        content = content.strip("`").replace("json\n", "", 1).strip()
                    try:
                        return json.loads(content)
                    except json.JSONDecodeError:
                        return {"summary": content, "rationales": {}}

                for tc in tool_calls:
                    fn_name = tc["function"]["name"]
                    raw_args = tc["function"].get("arguments") or "{}"
                    try:
                        parsed_args = json.loads(raw_args)
                    except json.JSONDecodeError:
                        parsed_args = {}
                    tool_result = self._execute_tool(fn_name, parsed_args, state, profile, trace)
                    messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": tc["id"],
                            "content": json.dumps(tool_result),
                        }
                    )
        return None

    def build_routine(
        self,
        profile: UserProfile,
        previous_steps: Optional[list[RoutineStep]] = None,
        previous_budget_usd: Optional[float] = None,
        force_fast_local: bool = False,
    ) -> RoutineResponse:
        state: dict[str, Any] = {}
        trace: list[ToolTraceEntry] = []
        extra_warnings: list[str] = []

        use_llm = (not force_fast_local) and self._should_use_llm(profile)
        llm_enrichment: Optional[dict[str, Any]] = None
        ai_mode_used = "local_rag_agent"
        model_used = "hybrid-tfidf-rag + mckp-dp-v1"

        if use_llm:
            try:
                llm_enrichment = self._run_llm_loop(profile, state, trace)
                ai_mode_used = "llm_agent"
                model_used = settings.llm_model
            except Exception as exc:
                extra_warnings.append(
                    f"Remote LLM call unavailable ({type(exc).__name__}); seamlessly completed with Local Hybrid RAG + MCKP Agent."
                )

        # Guarantee all 4 grounding & safety tools ran even if LLM skipped one or fell back
        if "owned" not in state:
            self._execute_tool("analyze_owned_products", {}, state, profile, trace)
        if not any(t.tool_name == "search_catalog" for t in trace):
            for dom in profile.domains:
                self._execute_tool(
                    "search_catalog",
                    {"domain": dom, "query": profile.concerns_text[:120], "max_price": profile.budget_usd, "top_k": 5},
                    state,
                    profile,
                    trace,
                )
        if "opt" not in state:
            self._execute_tool("optimize_routine_budget", {"budget_usd": profile.budget_usd}, state, profile, trace)
        if "conflicts" not in state:
            self._execute_tool("check_ingredient_interactions", {}, state, profile, trace)

        opt: OptimizationResult = state["opt"]
        conflicts: list[IngredientInteraction] = state["conflicts"]
        synergies: list[IngredientInteraction] = state["synergies"]
        warnings: list[str] = list(state.get("warnings", [])) + opt.repair_notes + extra_warnings

        if opt.missing_slots:
            missing_names = ", ".join(SLOT_METADATA[s]["label"] for s in opt.missing_slots if s in SLOT_METADATA)
            warnings.append(
                f"Budget of ${profile.budget_usd:.2f} could not cover all core slots ({missing_names}). Try increasing budget or adding items you already own."
            )

        # Apply LLM-written rationales ONLY to verified grounded steps (never alter IDs or prices!)
        steps = opt.steps
        if llm_enrichment and isinstance(llm_enrichment.get("rationales"), dict):
            rat_map = llm_enrichment["rationales"]
            for step in steps:
                custom_rat = rat_map.get(step.product_id)
                if isinstance(custom_rat, str) and len(custom_rat.strip()) > 12:
                    step.rationale = custom_rat.strip()

        budget_diff = (
            compute_budget_diff(
                previous_steps=previous_steps,
                new_steps=steps,
                old_budget=previous_budget_usd if previous_budget_usd is not None else profile.budget_usd,
                new_budget=profile.budget_usd,
            )
            if previous_steps
            else []
        )

        schedule = _build_schedule(steps)
        monthly_total = round(sum((s.monthly_cost_usd or 0.0) for s in steps), 2)

        summary = (
            llm_enrichment["summary"].strip()
            if (llm_enrichment and isinstance(llm_enrichment.get("summary"), str) and len(llm_enrichment["summary"].strip()) > 20)
            else self._build_local_summary(profile, opt, synergies, conflicts, budget_diff)
        )

        return RoutineResponse(
            ai_mode_used=ai_mode_used,  # type: ignore[arg-type]
            model_used=model_used,
            budget_usd=round(profile.budget_usd, 2),
            total_new_spend_usd=opt.total_new_spend_usd,
            remaining_budget_usd=opt.remaining_budget_usd,
            owned_savings_usd=opt.owned_savings_usd,
            estimated_monthly_cost_usd=monthly_total,
            steps=steps,
            schedule=schedule,
            conflicts=conflicts,
            synergies=synergies,
            warnings=warnings,
            summary=summary,
            budget_diff=budget_diff,
            tool_trace=trace,
            missing_slots=opt.missing_slots,
        )
