"""Tool-Using RoutineMatch AI Agent Loop (unified currency, 7 domains, Russian summaries)."""

from __future__ import annotations

import json
import time
from typing import Any, Optional

import httpx

from app.ai.compatibility import CompatibilityEngine, RoutineItemRef, product_to_ref
from app.ai.optimizer import BudgetOptimizer, OptimizationResult, compute_budget_diff
from app.ai.retriever import HybridRetriever
from app.catalog import DOMAIN_LABELS_RU, SLOT_METADATA, ProductCatalog
from app.config import settings
from app.currency import count_ru
from app.currency import FX_DISCLOSURE_RU, format_amount_from_usd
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
            "description": "Resolve the user's already-owned products into verified routine slots and known ingredients without inventing unknown compositions.",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_catalog",
            "description": "Search the verified skincare, haircare, bodycare, hands/lips, fragrance, and makeup catalog.",
            "parameters": {
                "type": "object",
                "properties": {
                    "domain": {
                        "type": "string",
                        "enum": ["skincare", "haircare", "bodycare", "hands_lips", "grooming", "fragrance", "makeup", "oral", "nails"],
                    },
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
            "description": "Run the exact budget solver to assemble a routine strictly within the user's budget while keeping owned products at zero cost and respecting complexity and pinned items.",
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
            "description": "Audit the routine for known active-ingredient conflicts, synergies, and unknown-composition limitations.",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
]

SYSTEM_PROMPT = """Ты — MySelfCare, персональный помощник по подбору ухода, парфюмерии и косметики в рамках бюджета.
Обязательно вызови инструменты:
1. `analyze_owned_products` — учесть средства с полки без повторных расходов.
2. `search_catalog` — посмотреть подходящие позиции каталога.
3. `optimize_routine_budget` — собрать проверенный набор в рамках бюджета и сложности.
4. `check_ingredient_interactions` — проверить известные взаимодействия активов.

СТРОГИЕ ПРАВИЛА:
- Никогда не выдумывай товары, цены или составы вне результатов инструментов.
- Не давай медицинских диагнозов и категоричных обещаний («полностью безопасно», «лечит», «точно подойдёт»).
- Пиши на русском языке, сохраняя оригинальные названия брендов и средств.
- Все суммы указывай только в валюте профиля пользователя.
- В финальном ответе верни ТОЛЬКО валидный JSON:
  {
    "summary": "2–3 понятных предложения о стратегии набора, расходах, учтённых средствах с полки и ограничениях.",
    "rationales": {
      "<product_id>": "1 конкретное предложение на русском, зачем средство включено именно этому пользователю."
    }
  }
"""


def _build_schedule(steps: list[RoutineStep]) -> RoutineSchedule:
    am_steps: list[ScheduleItem] = []
    pm_steps: list[ScheduleItem] = []
    hair_steps: list[ScheduleItem] = []
    body_hands_steps: list[ScheduleItem] = []
    grooming_steps: list[ScheduleItem] = []
    optional_steps: list[ScheduleItem] = []

    skincare_order = {"makeup_remover": 0, "cleanser": 1, "toner_exfoliant": 2, "serum_treatment": 3, "moisturizer": 4, "sunscreen": 5}
    hair_order = {"shampoo": 1, "conditioner": 2, "hair_treatment": 3, "heat_protectant": 4, "hair_styling": 5}
    body_order = {"body_cleanser": 1, "bath_tools": 2, "body_moisturizer": 3, "deodorant": 4, "body_treatment": 5, "lip_balm": 6, "hand_cream": 7, "foot_care": 8, "nail_care": 9, "nail_polish": 10, "nail_polish_remover": 11}
    grooming_order = {"razor": 0, "shaving_prep": 1, "hair_removal": 2, "aftershave": 3, "beard_care": 4}
    opt_order = {"fragrance": 1, "base_makeup": 2, "brow_lash": 3, "lip_makeup": 4}

    skincare = sorted([s for s in steps if s.domain == "skincare"], key=lambda s: skincare_order.get(s.slot, 9))
    haircare = sorted([s for s in steps if s.domain == "haircare"], key=lambda s: hair_order.get(s.slot, 9))
    body_hands = sorted([s for s in steps if s.domain in ("bodycare", "hands_lips", "nails")], key=lambda s: body_order.get(s.slot, 9))
    grooming = sorted([s for s in steps if s.domain == "grooming"], key=lambda s: grooming_order.get(s.slot, 9))
    optional = sorted([s for s in steps if s.domain in ("fragrance", "makeup")], key=lambda s: opt_order.get(s.slot, 9))

    # Teeth open both the morning and the evening; floss and mouthwash stay in the evening.
    oral_order = {"dental_floss": 0, "toothbrush": 1, "toothpaste": 2, "mouthwash": 3}
    oral = sorted([s for s in steps if s.domain == "oral"], key=lambda s: oral_order.get(s.slot, 9))

    am_idx = 1
    pm_idx = 1
    for s in oral + skincare:
        u = s.usage_time.upper()
        if s.domain == "oral":
            in_am = s.slot in ("toothbrush", "toothpaste")
            in_pm = True
        elif s.slot == "makeup_remover":
            in_am = False
            in_pm = True
        else:
            in_am = "AM" in u or "УТР" in u or s.slot == "sunscreen"
            in_pm = ("PM" in u or "ВЕЧЕР" in u or "НОЧ" in u) and s.slot != "sunscreen"
            if not in_am and not in_pm:
                in_am = True
                in_pm = True

        if in_am:
            am_steps.append(
                ScheduleItem(
                    order=am_idx,
                    slot=s.slot,
                    slot_label=s.slot_label,
                    product_id=s.product_id,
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
                    slot=s.slot,
                    slot_label=s.slot_label,
                    product_id=s.product_id,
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
                slot=s.slot,
                slot_label=s.slot_label,
                product_id=s.product_id,
                product_name=s.name,
                status=s.status,
                usage_note=s.usage_time,
            )
        )

    for idx, s in enumerate(body_hands, start=1):
        body_hands_steps.append(
            ScheduleItem(
                order=idx,
                slot=s.slot,
                slot_label=s.slot_label,
                product_id=s.product_id,
                product_name=s.name,
                status=s.status,
                usage_note=s.usage_time,
            )
        )

    for idx, s in enumerate(grooming, start=1):
        grooming_steps.append(
            ScheduleItem(
                order=idx,
                slot=s.slot,
                slot_label=s.slot_label,
                product_id=s.product_id,
                product_name=s.name,
                status=s.status,
                usage_note=s.usage_time,
            )
        )

    for idx, s in enumerate(optional, start=1):
        optional_steps.append(
            ScheduleItem(
                order=idx,
                slot=s.slot,
                slot_label=s.slot_label,
                product_id=s.product_id,
                product_name=s.name,
                status=s.status,
                usage_note=s.usage_time,
            )
        )

    return RoutineSchedule(
        am=am_steps,
        pm=pm_steps,
        haircare=hair_steps,
        body_hands=body_hands_steps,
        grooming=grooming_steps,
        optional_extras=optional_steps,
    )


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
                    ingredients_known=s.ingredients_known,
                )
            )
    return refs


class RoutineMatchAgent:
    """Orchestrates catalog search, compatibility audit, and exact budget optimization."""

    def __init__(self, catalog: ProductCatalog):
        self.catalog = catalog
        self.retriever = HybridRetriever(catalog)
        self.compatibility = CompatibilityEngine(catalog)
        self.optimizer = BudgetOptimizer(catalog, self.retriever, self.compatibility)

    def _should_use_llm(self, profile: UserProfile) -> bool:
        mode = profile.ai_mode if profile.ai_mode != "auto" else settings.routinematch_ai_mode
        if mode == "local":
            return False
        # Keep fast deterministic routine assembly unless cloud LLM is configured or user explicitly requested "llm"
        if mode == "llm":
            return settings.cloud_llm_configured
        return settings.cloud_llm_configured

    def _unavailable_slots(self, profile: UserProfile, missing_slots: list[str]) -> list[str]:
        """Missing steps that no allowed product covers, whatever the budget is."""
        if not profile.stores and not profile.blocked_product_ids:
            return []
        return [
            slot
            for slot in missing_slots
            if not self.catalog.filter_products(
                category=slot,
                avoidances=profile.avoidances,
                exclude_ids=set(profile.blocked_product_ids),
                stores=profile.store_names,
                gender=profile.gender,
            )
        ]

    def _compute_budget_solutions(self, profile: UserProfile, missing_slots: list[str]) -> list[str]:
        if not missing_slots:
            return []
        currency = profile.currency
        min_extra_usd = 0.0
        for slot in missing_slots:
            pool = self.catalog.filter_products(
                category=slot,
                avoidances=profile.avoidances,
                exclude_ids=set(profile.disliked_product_ids) | set(profile.blocked_product_ids),
                stores=profile.store_names,
                gender=profile.gender,
            )
            if pool:
                min_extra_usd += min(p.price_usd for p in pool)

        solutions: list[str] = []
        if profile.stores and self._unavailable_slots(profile, missing_slots):
            solutions.append("Добавьте ещё один магазин в профиле, чтобы закрыть эти шаги.")
        if min_extra_usd > 0:
            solutions.append(
                f"Увеличьте бюджет примерно на {format_amount_from_usd(min_extra_usd, currency)}, чтобы покрыть недостающие базовые шаги."
            )
        solutions.append("Отметьте на «Моей полке» средства, которые у вас уже есть — они закроют свои шаги без затрат.")
        if len(profile.domains) > 1:
            solutions.append("Или оставьте пока 1–2 приоритетные категории в профиле, а остальные докупите позже.")
        elif profile.routine_complexity != "minimal":
            solutions.append("Переключите сложность на «Минимальную рутину», чтобы оставить только базовые шаги.")
        return solutions

    def _build_local_summary_ru(
        self,
        profile: UserProfile,
        opt: OptimizationResult,
        synergies: list[IngredientInteraction],
        conflicts: list[IngredientInteraction],
        budget_diff: list[BudgetDiffItem],
    ) -> str:
        currency = profile.currency
        rec_count = sum(1 for s in opt.steps if s.status == "recommended")
        owned_count = sum(1 for s in opt.steps if s.status == "owned")
        complexity_ru = {
            "minimal": "минимальный",
            "standard": "стандартный",
            "extended": "расширенный",
        }.get(profile.routine_complexity, "стандартный")

        spend_str = format_amount_from_usd(opt.total_new_spend_usd, currency)
        budget_str = format_amount_from_usd(profile.budget_usd, currency)
        rem_str = format_amount_from_usd(opt.remaining_budget_usd, currency)

        if opt.missing_slots:
            missing_labels = ", ".join(SLOT_METADATA[s]["label"] for s in opt.missing_slots if s in SLOT_METADATA)
            lead = (
                f"Подобран неполный набор ({count_ru(len(opt.steps))}: докупить {rec_count}, уже есть {owned_count}) "
                f"на {spend_str} при бюджете {budget_str}. "
                f"Не вошли базовые категории: {missing_labels}."
            )
        else:
            lead = (
                f"Собран {complexity_ru} набор ({count_ru(len(opt.steps))}: докупить {rec_count}, уже есть {owned_count}) "
                f"на {spend_str} из {budget_str} (остаток {rem_str})."
            )

        parts = [lead]
        if owned_count > 0:
            saved_str = format_amount_from_usd(opt.owned_savings_usd, currency)
            parts.append(f"Средства с вашей полки учтены без повторных трат (ориентировочная экономия {saved_str}).")
        if synergies:
            parts.append(f"Удачная связка активов: {synergies[0].title}.")
        if conflicts:
            parts.append(f"Обнаружено замечаний по сочетаемости: {len(conflicts)} — проверьте подсказки ниже.")
        if budget_diff:
            changed = sum(1 for d in budget_diff if d.action != "kept")
            if changed:
                parts.append(f"После изменения бюджета обновлено позиций: {changed}.")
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
            resolved, unresolved = self.catalog.resolve_owned_products(
                profile.owned_products,
                currency=profile.currency,
            )
            state["owned"] = resolved
            state["unresolved_owned"] = unresolved
            result = {
                "count": len(resolved),
                "owned_products": [o.model_dump() for o in resolved],
                "unresolved": unresolved,
            }
            summary = f"Учтено {len(resolved)} средств с полки" + (
                f"; требуют подтверждения: {len(unresolved)}" if unresolved else "."
            )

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
                        "display_price": format_amount_from_usd(c.product.price_usd, profile.currency),
                        "match_reasons": c.match_reasons,
                        "key_ingredients": c.product.key_ingredients,
                    }
                    for c in cands
                ]
            }
            top_name = cands[0].product.name if cands else "нет"
            summary = f"Поиск в «{DOMAIN_LABELS_RU.get(domain or '', domain or 'все')}»: найдено {len(cands)} (лидер: {top_name})."

        elif tool_name == "optimize_routine_budget":
            if "owned" not in state:
                resolved, unresolved = self.catalog.resolve_owned_products(
                    profile.owned_products,
                    currency=profile.currency,
                )
                state["owned"] = resolved
                state["unresolved_owned"] = unresolved
            effective_profile = profile
            if "budget_usd" in args and args["budget_usd"] is not None:
                effective_profile = profile.model_copy(update={"budget_usd": float(args["budget_usd"])})
            opt = self.optimizer.optimize(effective_profile, state["owned"])
            state["opt"] = opt
            result = {
                "currency": effective_profile.currency,
                "budget_usd": effective_profile.budget_usd,
                "total_new_spend_usd": opt.total_new_spend_usd,
                "display_spend": format_amount_from_usd(opt.total_new_spend_usd, effective_profile.currency),
                "display_budget": format_amount_from_usd(effective_profile.budget_usd, effective_profile.currency),
                "missing_slots": opt.missing_slots,
                "steps": [
                    {
                        "slot": s.slot,
                        "status": s.status,
                        "product_id": s.product_id,
                        "name": s.name,
                        "display_price": s.display_price,
                        "match_reasons": s.match_reasons,
                    }
                    for s in opt.steps
                ],
            }
            summary = (
                f"Подобрано {count_ru(len(opt.steps))} на {format_amount_from_usd(opt.total_new_spend_usd, effective_profile.currency)} "
                f"из {format_amount_from_usd(effective_profile.budget_usd, effective_profile.currency)}."
            )

        elif tool_name == "check_ingredient_interactions":
            opt = state.get("opt")
            if opt is None:
                if "owned" not in state:
                    resolved, unresolved = self.catalog.resolve_owned_products(
                        profile.owned_products,
                        currency=profile.currency,
                    )
                    state["owned"] = resolved
                    state["unresolved_owned"] = unresolved
                opt = self.optimizer.optimize(profile, state["owned"])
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
            summary = f"Проверено {len(refs)} позиций: конфликтов {len(conflicts)}, синергий {len(synergies)}."

        else:
            result = {"error": f"Unknown tool: {tool_name}"}
            summary = f"Неизвестный инструмент '{tool_name}'."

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
        url = settings.llm_base_url.rstrip("/") + "/chat/completions"
        headers = {
            "Authorization": f"Bearer {settings.llm_api_key}",
            "Content-Type": "application/json",
        }
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {
                "role": "user",
                "content": f"Подбери персональный набор для профиля:\n{profile.model_dump_json(indent=2)}",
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
                            "content": json.dumps(tool_result, ensure_ascii=False),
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
        model_used = "local-catalog-optimizer-v2"

        if use_llm:
            try:
                llm_enrichment = self._run_llm_loop(profile, state, trace)
                ai_mode_used = "llm_agent"
                model_used = settings.llm_model
            except Exception as exc:
                extra_warnings.append(
                    f"Внешняя модель недоступна ({type(exc).__name__}); набор собран локально по каталогу."
                )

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
        unresolved_owned: list[str] = state.get("unresolved_owned", [])
        warnings: list[str] = list(state.get("warnings", [])) + opt.repair_notes + extra_warnings

        missing_labels = [SLOT_METADATA[s]["label"] for s in opt.missing_slots if s in SLOT_METADATA]
        budget_solutions = self._compute_budget_solutions(profile, opt.missing_slots)
        unavailable = self._unavailable_slots(profile, opt.missing_slots)
        unavailable_labels = [SLOT_METADATA[s]["label"] for s in unavailable]
        over_budget = [SLOT_METADATA[s]["label"] for s in opt.missing_slots if s in SLOT_METADATA and s not in unavailable]
        if over_budget:
            warnings.append(
                f"Неполный набор: бюджета {format_amount_from_usd(profile.budget_usd, profile.currency)} не хватило на базовые категории ({', '.join(over_budget)})."
            )
        if unavailable_labels:
            warnings.append(f"Неполный набор: в выбранных магазинах нет категорий ({', '.join(unavailable_labels)}).")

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
                currency=profile.currency,
            )
            if previous_steps
            else []
        )

        schedule = _build_schedule(steps)
        monthly_total = round(sum((s.monthly_cost_usd or 0.0) for s in steps), 2)
        currency = profile.currency

        summary = (
            llm_enrichment["summary"].strip()
            if (
                llm_enrichment
                and isinstance(llm_enrichment.get("summary"), str)
                and len(llm_enrichment["summary"].strip()) > 20
            )
            else self._build_local_summary_ru(profile, opt, synergies, conflicts, budget_diff)
        )

        return RoutineResponse(
            ai_mode_used=ai_mode_used,  # type: ignore[arg-type]
            model_used=model_used,
            currency=currency,
            fx_disclosure=FX_DISCLOSURE_RU if currency == "KZT" else "Цены указаны ориентировочно в USD по каталогу прототипа.",
            budget_usd=round(profile.budget_usd, 2),
            total_new_spend_usd=opt.total_new_spend_usd,
            remaining_budget_usd=opt.remaining_budget_usd,
            owned_savings_usd=opt.owned_savings_usd,
            estimated_monthly_cost_usd=monthly_total,
            display_budget=format_amount_from_usd(profile.budget_usd, currency),
            display_total_spend=format_amount_from_usd(opt.total_new_spend_usd, currency),
            display_remaining=format_amount_from_usd(opt.remaining_budget_usd, currency),
            display_owned_savings=format_amount_from_usd(opt.owned_savings_usd, currency),
            display_monthly_cost=format_amount_from_usd(monthly_total, currency),
            is_complete_routine=(len(opt.missing_slots) == 0),
            steps=steps,
            schedule=schedule,
            conflicts=conflicts,
            synergies=synergies,
            warnings=warnings,
            budget_solutions=budget_solutions,
            unresolved_owned=unresolved_owned,
            summary=summary,
            budget_diff=budget_diff,
            tool_trace=trace,
            missing_slots=opt.missing_slots,
            missing_slot_labels=missing_labels,
            unavailable_slot_labels=unavailable_labels,
        )
