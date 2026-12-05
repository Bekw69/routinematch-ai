"""Contextual RoutineMatch Assistant with explicit apply-before-mutate proposals
and honest LLM availability / error handling."""

from __future__ import annotations

import json
import re
from typing import Any, Optional

import httpx

from app.ai.agent import RoutineMatchAgent
from app.ai.retriever import INTENSITY_LABELS_RU, humanize_ingredient
from app.catalog import DOMAIN_LABELS_RU, SLOT_METADATA, ProductCatalog
from app.config import settings
from app.currency import CurrencyCode, currency_to_usd, format_amount_from_usd
from app.models import (
    ChatProposal,
    OwnedProductInput,
    ProposalAction,
    RoutineResponse,
    RoutineStep,
    UserProfile,
)


INTENSITY_RANK = {"light": 1, "moderate": 2, "strong": 3}

SLOT_TEXT_ALIASES: dict[str, list[str]] = {
    "cleanser": ["умывал", "очищен", "пенк", "гель для лица", "cleanser"],
    "moisturizer": ["крем для лица", "увлажняющ", "moisturizer", "крем"],
    "sunscreen": ["spf", "спф", "солнцезащит", "санскрин", "sunscreen"],
    "serum_treatment": ["сыворот", "актив", "ретинол", "serum"],
    "toner_exfoliant": ["тонер", "тоник", "кислот", "эксфолиант", "toner"],
    "shampoo": ["шампун", "shampoo"],
    "conditioner": ["кондиционер", "бальзам для волос", "conditioner"],
    "hair_treatment": ["маск", "масло для волос", "кожи головы", "hair"],
    "body_cleanser": ["гель для душа", "масло для душа", "очищение тела", "body wash"],
    "body_moisturizer": ["крем для тела", "лосьон для тела", "увлажнение тела"],
    "deodorant": ["дезодорант", "антиперспирант", "deodorant"],
    "lip_balm": ["бальзам для губ", "губ"],
    "hand_cream": ["крем для рук", "рук"],
    "fragrance": ["аромат", "парфюм", "духи", "туалетн", "fragrance", "perfume"],
    "base_makeup": ["тон", "bb", "бб", "тональн"],
    "brow_lash": ["тушь", "бров", "ресниц"],
    "lip_makeup": ["помад", "блеск", "тинт"],
}


def _fmt_delta(delta_usd: float, currency: CurrencyCode) -> str:
    if abs(delta_usd) < 0.01:
        return "без изменения цены"
    sign = "+" if delta_usd > 0 else "−"
    return f"{sign}{format_amount_from_usd(abs(delta_usd), currency)}"


def _extract_budget_from_text(text: str, currency: CurrencyCode) -> Optional[float]:
    """Parse an explicit target budget number from user message and convert to USD."""
    lower = text.lower()
    # Match numbers like "20 000", "25000", "45$", "$40", "15000 тг"
    match = re.search(r"(\d[\d\s]{1,7}|\d+)(?:\s*(₸|тг|тенге|kzt|\$|usd|доллар))?", lower)
    if not match:
        return None
    raw_num = int(re.sub(r"\s+", "", match.group(1)))
    unit = (match.group(2) or "").strip()
    if raw_num <= 0:
        return None
    if unit in ("$", "usd", "доллар"):
        return float(raw_num)
    if unit in ("₸", "тг", "тенге", "kzt"):
        return currency_to_usd(float(raw_num), "KZT")
    # Infer by magnitude when currency is KZT
    if currency == "KZT" and raw_num >= 1000:
        return currency_to_usd(float(raw_num), "KZT")
    return currency_to_usd(float(raw_num), currency)


def _find_mentioned_steps(text: str, steps: list[RoutineStep]) -> list[RoutineStep]:
    lower = text.lower()
    # 1. Direct product or brand name hit
    direct_hits = [
        s for s in steps
        if s.name.lower() in lower or (len(s.brand) >= 3 and s.brand.lower() in lower)
    ]
    if direct_hits:
        return direct_hits

    # 2. Specific slot keywords (longest alias first to distinguish "крем для рук" vs "крем")
    matched: list[RoutineStep] = []
    # Check specific multi-word phrases first
    for s in steps:
        aliases = sorted(SLOT_TEXT_ALIASES.get(s.slot, []), key=len, reverse=True)
        for alias in aliases:
            if len(alias) >= 6 and alias in lower:
                matched.append(s)
                break
    if matched:
        return matched

    for s in steps:
        aliases = SLOT_TEXT_ALIASES.get(s.slot, [])
        if any(alias in lower for alias in aliases):
            matched.append(s)
    return matched


class RoutineAssistant:
    """Contextual multi-turn assistant that never silently mutates user state."""

    def __init__(self, catalog: ProductCatalog, agent: RoutineMatchAgent):
        self.catalog = catalog
        self.agent = agent

    def _build_local_reply_and_proposal(
        self,
        user_text: str,
        profile: Optional[UserProfile],
        routine: Optional[RoutineResponse],
        shelf: list[dict[str, Any]],
        currency: CurrencyCode,
    ) -> tuple[str, Optional[ChatProposal]]:
        lower = user_text.lower().strip()

        if profile is None or routine is None:
            return (
                "Чтобы обсудить конкретные замены и бюджет, сначала заполните короткую анкету в разделе «Моя рутина» — "
                "достаточно выбрать интересующие категории и ориентировочный бюджет.",
                None,
            )

        steps = routine.steps
        recommended_steps = [s for s in steps if s.status == "recommended"]
        owned_from_shelf = [
            OwnedProductInput(
                product_id=it.get("product_id"),
                custom_name=it["name"],
                domain=it["domain"],
                category=it["category"],
                key_ingredients=it.get("key_ingredients", []),
                ingredients_known=it.get("ingredients_known", False),
                confirmed_manual=True,
                price_usd=it.get("price_usd"),
                shelf_item_id=it["id"],
            )
            for it in shelf
            if it["status"] == "using" and it.get("in_active_routine", True)
        ]
        resolved_owned, _ = self.catalog.resolve_owned_products(owned_from_shelf, currency=currency)

        # 1. "Почему ты выбрал ..." / explanation query
        if any(k in lower for k in ("почему", "зачем", "объясн", "расскажи о", "why")):
            targets = _find_mentioned_steps(lower, steps)
            if not targets:
                names = ", ".join(f"«{s.slot_label}: {s.name}»" for s in steps[:5])
                return (
                    f"Уточните, пожалуйста, о каком именно средстве рассказать? Сейчас в рутине: {names}.",
                    None,
                )
            if len(targets) > 1:
                opts = ", ".join(f"{t.slot_label} ({t.name})" for t in targets)
                return (
                    f"В рутине несколько похожих позиций: {opts}. Напишите, про какую из них рассказать подробнее.",
                    None,
                )
            t = targets[0]
            reasons = "; ".join(t.match_reasons) if t.match_reasons else t.rationale
            ings = ", ".join(humanize_ingredient(i) for i in t.key_ingredients[:4]) if t.key_ingredients else "не указаны"
            lim_text = (" Ограничения данных: " + " ".join(t.data_limitations)) if t.data_limitations else ""
            status_note = (
                "Оно уже есть на вашей полке, поэтому учтено без новых расходов."
                if t.status == "owned"
                else f"Ориентировочная цена: {format_amount_from_usd(t.effective_cost_usd, currency)}."
            )
            return (
                f"**{t.name}** ({t.slot_label}) включено в набор по следующим причинам: {reasons}. "
                f"Ключевые компоненты по каталогу: {ings}. Режим использования: {t.usage_time}. {status_note}{lim_text}",
                None,
            )

        # 2. "У меня уже есть ..." / "я купил ..."
        if any(k in lower for k in ("уже есть", "у меня есть", "купил", "купила", "есть этот", "есть эта")):
            targets = _find_mentioned_steps(lower, recommended_steps)
            if not targets:
                if not recommended_steps:
                    return ("Все текущие шаги рутины уже отмечены как имеющиеся на полке.", None)
                opts = ", ".join(f"{s.slot_label} — {s.name}" for s in recommended_steps[:5])
                return (
                    f"Не удалось однозначно понять, какое средство вы имеете в виду. Уточните название или категорию из списка к покупке: {opts}.",
                    None,
                )
            if len(targets) > 1:
                opts = ", ".join(f"{s.slot_label} ({s.name})" for s in targets)
                return (
                    f"Уточните, какое именно средство уже есть у вас: {opts}?",
                    None,
                )
            t = targets[0]
            delta = -t.effective_cost_usd
            new_spend = max(0.0, round(routine.total_new_spend_usd + delta, 2))
            proposal = ChatProposal(
                title="Перенести средство на «Мою полку»",
                summary=(
                    f"Отметить {t.name} ({t.slot_label}) как «Уже есть» и убрать из списка покупок "
                    f"(экономия {format_amount_from_usd(t.effective_cost_usd, currency)})."
                ),
                actions=[
                    ProposalAction(
                        action_type="mark_owned",
                        slot=t.slot,
                        product_id=t.product_id,
                        product_name=t.name,
                        price_delta_usd=delta,
                        display_delta=_fmt_delta(delta, currency),
                        reason="Средство уже есть у вас — оно сохранится на полке и не будет учитываться в новых тратах.",
                    )
                ],
                total_price_delta_usd=delta,
                display_total_delta=_fmt_delta(delta, currency),
                projected_spend_usd=new_spend,
                display_projected_spend=format_amount_from_usd(new_spend, currency),
            )
            return (
                f"Могу перенести **{t.name}** на вашу полку со статусом «Использую» и убрать его из суммы докупки. "
                f"Новые траты снизятся до {proposal.display_projected_spend}. Нажмите «Применить», чтобы обновить полку и рутину.",
                proposal,
            )

        # 3. "Это средство мне не подошло" / disliked
        if any(k in lower for k in ("не подош", "не нравится", "раздража", "аллерги", "не хочу этот", "убери этот")):
            targets = _find_mentioned_steps(lower, steps)
            if not targets:
                opts = ", ".join(f"{s.slot_label} ({s.name})" for s in steps[:5])
                return (
                    f"Уточните, пожалуйста, какое именно средство вам не подошло? Сейчас в рутине: {opts}.",
                    None,
                )
            if len(targets) > 1:
                opts = ", ".join(f"{s.slot_label} ({s.name})" for s in targets)
                return (
                    f"Уточните, пожалуйста, какое средство отметить как «Не подошло»: {opts}?",
                    None,
                )
            t = targets[0]
            alts = self.agent.optimizer.get_slot_alternatives(
                slot=t.slot,
                profile=profile,
                owned_products=resolved_owned,
                current_product_id=t.product_id,
                other_steps=steps,
                limit=3,
            )
            actions = [
                ProposalAction(
                    action_type="mark_disliked",
                    slot=t.slot,
                    product_id=t.product_id,
                    product_name=t.name,
                    price_delta_usd=0.0,
                    display_delta="исключить из подбора",
                    reason="Средство получит статус «Не подошёл» на полке и не будет рекомендоваться повторно.",
                )
            ]
            delta = 0.0
            if alts:
                best_alt = alts[0]
                delta = round(best_alt["price_usd"] - t.effective_cost_usd, 2)
                actions.append(
                    ProposalAction(
                        action_type="replace_slot",
                        slot=t.slot,
                        product_id=best_alt["product_id"],
                        product_name=best_alt["name"],
                        old_product_name=t.name,
                        price_delta_usd=delta,
                        display_delta=_fmt_delta(delta, currency),
                        reason=f"Альтернатива из каталога: {', '.join(best_alt['differences'] or best_alt['match_reasons'])}.",
                    )
                )
                reply = (
                    f"Предлагаю отметить **{t.name}** как «Не подошёл» (больше не будет предлагаться автоматически) "
                    f"и заменить этот шаг на **{best_alt['name']}** ({best_alt['display_price']})."
                )
            else:
                delta = -t.effective_cost_usd
                reply = (
                    f"Могу отметить **{t.name}** как «Не подошёл» и убрать его из активной рутины. "
                    "В каталоге сейчас нет другой подходящей замены с учётом ваших фильтров."
                )
            new_spend = max(0.0, round(routine.total_new_spend_usd + delta, 2))
            proposal = ChatProposal(
                title=f"Исключить {t.name} и обновить шаг",
                summary=reply,
                actions=actions,
                total_price_delta_usd=delta,
                display_total_delta=_fmt_delta(delta, currency),
                projected_spend_usd=new_spend,
                display_projected_spend=format_amount_from_usd(new_spend, currency),
            )
            return (
                reply + " Проверьте предложение ниже и нажмите «Применить», если подходит.",
                proposal,
            )

        # 4. Fragrance intensity / replacement request
        if any(k in lower for k in ("аромат", "парфюм", "духи", "интенсивн", "шлейф", "полегче запах")):
            frag_step = next((s for s in steps if s.slot == "fragrance"), None)
            if not frag_step:
                return (
                    "Сейчас категория «Парфюмерия» не включена в вашу рутину. Вы можете добавить её в разделе «Профиль».",
                    None,
                )
            wants_lighter = any(k in lower for k in ("менее", "легч", "лёгк", "тише", "свеж", "офис", "не резк"))
            wants_stronger = any(k in lower for k in ("ярче", "сильн", "вечер", "насыщен", "стойк"))

            current_prod = self.catalog.by_id.get(frag_step.product_id)
            cur_rank = INTENSITY_RANK.get(current_prod.fragrance_intensity or "moderate", 2) if current_prod else 2

            pool = [
                p
                for p in self.catalog.products
                if p.category == "fragrance"
                and p.id != frag_step.product_id
                and p.id not in set(profile.disliked_product_ids)
            ]
            if wants_lighter:
                lighter = [p for p in pool if INTENSITY_RANK.get(p.fragrance_intensity or "moderate", 2) < cur_rank]
                if not lighter:
                    lighter = [p for p in pool if p.fragrance_intensity == "light"]
                pool = lighter or pool
                pool.sort(key=lambda p: (INTENSITY_RANK.get(p.fragrance_intensity or "light", 1), p.price_usd))
            elif wants_stronger:
                pool = [p for p in pool if p.fragrance_intensity in ("moderate", "strong")] or pool
                pool.sort(key=lambda p: (-INTENSITY_RANK.get(p.fragrance_intensity or "moderate", 2), p.price_usd))
            else:
                pool.sort(key=lambda p: p.price_usd)

            if not pool:
                return ("В каталоге не нашлось другого аромата под этот запрос.", None)

            cand = pool[0]
            delta = round(cand.price_usd - frag_step.effective_cost_usd, 2)
            new_spend = max(0.0, round(routine.total_new_spend_usd + delta, 2))
            int_label = INTENSITY_LABELS_RU.get(cand.fragrance_intensity or "light", "лёгкая интенсивность")
            proposal = ChatProposal(
                title="Замена аромата",
                summary=f"Заменить {frag_step.name} на {cand.name} ({int_label}).",
                actions=[
                    ProposalAction(
                        action_type="replace_slot",
                        slot="fragrance",
                        product_id=cand.id,
                        product_name=cand.name,
                        old_product_name=frag_step.name,
                        price_delta_usd=delta,
                        display_delta=_fmt_delta(delta, currency),
                        reason=f"{int_label.capitalize()}, цена {format_amount_from_usd(cand.price_usd, currency)} (без изменения остальных шагов).",
                    )
                ],
                total_price_delta_usd=delta,
                display_total_delta=_fmt_delta(delta, currency),
                projected_spend_usd=new_spend,
                display_projected_spend=format_amount_from_usd(new_spend, currency),
            )
            return (
                f"Предлагаю заменить **{frag_step.name}** на более спокойный вариант — **{cand.name}** ({int_label}, "
                f"{format_amount_from_usd(cand.price_usd, currency)}). Разница в бюджете: {proposal.display_total_delta}.",
                proposal,
            )

        # 5. "Хочу меньше шагов" / simplify routine
        if any(k in lower for k in ("меньше шаг", "проще", "сократ", "минимальн", "упрост", "слишком много")):
            if profile.routine_complexity == "minimal":
                return (
                    "У вас уже выбрана минимальная рутина — в ней оставлены только базовые шаги выбранных категорий. "
                    "Если нужно ещё компактнее, можно отключить часть категорий в «Профиле».",
                    None,
                )
            sim_profile = profile.model_copy(update={"routine_complexity": "minimal"})
            sim_res = self.agent.build_routine(
                sim_profile,
                previous_steps=steps,
                previous_budget_usd=profile.budget_usd,
                force_fast_local=True,
            )
            delta = round(sim_res.total_new_spend_usd - routine.total_new_spend_usd, 2)
            removed = [d for d in sim_res.budget_diff if d.action == "removed"]
            actions = [
                ProposalAction(
                    action_type="set_complexity",
                    new_complexity="minimal",
                    price_delta_usd=delta,
                    display_delta=_fmt_delta(delta, currency),
                    reason=(
                        "Переключить на минимальную рутину (убрать дополнительные шаги: "
                        + ", ".join(r.slot_label for r in removed)
                        + ")."
                        if removed
                        else "Переключить профиль в режим минимальной рутины (только базовые шаги)."
                    ),
                )
            ]
            proposal = ChatProposal(
                title="Упростить до минимальной рутины",
                summary=f"Останется шагов: {len(sim_res.steps)} вместо {len(steps)}; стоимость покупок: {format_amount_from_usd(sim_res.total_new_spend_usd, currency)}.",
                actions=actions,
                total_price_delta_usd=delta,
                display_total_delta=_fmt_delta(delta, currency),
                projected_spend_usd=sim_res.total_new_spend_usd,
                display_projected_spend=format_amount_from_usd(sim_res.total_new_spend_usd, currency),
            )
            return (
                f"Могу перевести набор в **минимальную рутину** (останется {len(sim_res.steps)} базовых шагов). "
                f"Стоимость докупки составит {proposal.display_projected_spend} ({proposal.display_total_delta}). "
                "Нажмите «Применить», чтобы обновить рутину.",
                proposal,
            )

        # 6. "Сделай дешевле" / budget reduction
        if any(k in lower for k in ("дешев", "эконом", "сниз", "бюджет", "дорого", "улож", "cheaper")):
            parsed_target = _extract_budget_from_text(lower, currency)
            if parsed_target is not None and parsed_target < profile.budget_usd:
                target_budget_usd = max(5.0, parsed_target)
            else:
                # Target ~25% cheaper than current spend (or budget)
                base_usd = routine.total_new_spend_usd if routine.total_new_spend_usd > 0 else profile.budget_usd
                target_budget_usd = max(5.0, round(base_usd * 0.72, 1))

            sim_profile = profile.model_copy(update={"budget_usd": target_budget_usd})
            sim_res = self.agent.build_routine(
                sim_profile,
                previous_steps=steps,
                previous_budget_usd=profile.budget_usd,
                force_fast_local=True,
            )
            changes = [d for d in sim_res.budget_diff if d.action != "kept"]
            delta = round(sim_res.total_new_spend_usd - routine.total_new_spend_usd, 2)

            actions: list[ProposalAction] = [
                ProposalAction(
                    action_type="update_budget",
                    new_budget_usd=target_budget_usd,
                    price_delta_usd=delta,
                    display_delta=_fmt_delta(delta, currency),
                    reason=f"Снизить ориентир бюджета до {format_amount_from_usd(target_budget_usd, currency)}.",
                )
            ]
            for d in changes[:5]:
                if d.action in ("downgraded", "swapped", "upgraded"):
                    actions.append(
                        ProposalAction(
                            action_type="replace_slot",
                            slot=d.slot,
                            product_name=d.new_product,
                            old_product_name=d.previous_product,
                            price_delta_usd=d.price_delta_usd,
                            display_delta=d.display_delta,
                            reason=d.reason,
                        )
                    )
                elif d.action == "removed":
                    actions.append(
                        ProposalAction(
                            action_type="remove_slot",
                            slot=d.slot,
                            old_product_name=d.previous_product,
                            price_delta_usd=d.price_delta_usd,
                            display_delta=d.display_delta,
                            reason=d.reason,
                        )
                    )

            incomplete_note = (
                f" Внимание: при таком бюджете набор станет неполным — без шагов: {', '.join(sim_res.missing_slot_labels)}."
                if not sim_res.is_complete_routine
                else ""
            )
            proposal = ChatProposal(
                title=f"Снизить бюджет до {format_amount_from_usd(target_budget_usd, currency)}",
                summary=(
                    f"Новые расходы: {format_amount_from_usd(sim_res.total_new_spend_usd, currency)} "
                    f"вместо {format_amount_from_usd(routine.total_new_spend_usd, currency)} ({_fmt_delta(delta, currency)})."
                    + incomplete_note
                ),
                actions=actions,
                total_price_delta_usd=delta,
                display_total_delta=_fmt_delta(delta, currency),
                projected_spend_usd=sim_res.total_new_spend_usd,
                display_projected_spend=format_amount_from_usd(sim_res.total_new_spend_usd, currency),
            )
            return (
                f"Подобрал более бюджетный вариант на {proposal.display_projected_spend} ({proposal.display_total_delta})."
                f"{incomplete_note} Ниже показаны конкретные замены — изменения вступят в силу только после нажатия «Применить».",
                proposal,
            )

        # 7. Generic single-slot replacement request ("замени ...")
        if any(k in lower for k in ("замен", "поменя", "другой ", "другую ", "альтернатив")):
            targets = _find_mentioned_steps(lower, steps)
            if not targets:
                opts = ", ".join(f"{s.slot_label} ({s.name})" for s in steps[:5])
                return (
                    f"Уточните, пожалуйста, какое средство вы хотите заменить? Сейчас в рутине: {opts}.",
                    None,
                )
            if len(targets) > 1:
                opts = ", ".join(f"{s.slot_label} ({s.name})" for s in targets)
                return (
                    f"Нашлось несколько подходящих шагов: {opts}. Какой именно заменить?",
                    None,
                )
            t = targets[0]
            alts = self.agent.optimizer.get_slot_alternatives(
                slot=t.slot,
                profile=profile,
                owned_products=resolved_owned,
                current_product_id=t.product_id,
                other_steps=steps,
                limit=3,
            )
            if not alts:
                return (
                    f"Для шага «{t.slot_label}» в каталоге сейчас нет другой подходящей замены с учётом ваших фильтров.",
                    None,
                )
            alt = alts[0]
            delta = round(alt["price_usd"] - t.effective_cost_usd, 2)
            new_spend = max(0.0, round(routine.total_new_spend_usd + delta, 2))
            proposal = ChatProposal(
                title=f"Заменить «{t.slot_label}»",
                summary=f"{t.name} → {alt['name']} ({alt['display_delta']}).",
                actions=[
                    ProposalAction(
                        action_type="replace_slot",
                        slot=t.slot,
                        product_id=alt["product_id"],
                        product_name=alt["name"],
                        old_product_name=t.name,
                        price_delta_usd=delta,
                        display_delta=_fmt_delta(delta, currency),
                        reason=", ".join(alt["differences"] or alt["match_reasons"]) or "Альтернатива из каталога.",
                    )
                ],
                total_price_delta_usd=delta,
                display_total_delta=_fmt_delta(delta, currency),
                projected_spend_usd=new_spend,
                display_projected_spend=format_amount_from_usd(new_spend, currency),
            )
            return (
                f"Могу заменить **{t.name}** на **{alt['name']}** ({alt['display_price']}, {', '.join(alt['differences'][:2])}). "
                "Остальные шаги рутины не изменятся.",
                proposal,
            )

        # 8. Clarifying / helpful fallback (never claims to be a live generative LLM!)
        return (
            "Уточните, что именно вы хотите изменить или узнать по текущей рутине. Например:\n"
            "• «Сделай дешевле» или «Уложись в 20 000 ₸»\n"
            "• «Хочу меньше шагов»\n"
            "• «Почему ты выбрал этот шампунь?»\n"
            "• «У меня уже есть этот крем»\n"
            "• «Замени аромат на менее интенсивный»\n"
            "• «Это средство мне не подошло»",
            None,
        )

    def _try_llm_reply(
        self,
        user_text: str,
        history: list[dict[str, Any]],
        profile: Optional[UserProfile],
        routine: Optional[RoutineResponse],
        shelf: list[dict[str, Any]],
        local_proposal: Optional[ChatProposal],
        currency: CurrencyCode,
    ) -> str:
        """Query the configured server-side LLM using real routine/shelf/catalog context."""
        url = settings.llm_base_url.rstrip("/") + "/chat/completions"
        headers = {
            "Authorization": f"Bearer {settings.llm_api_key}",
            "Content-Type": "application/json",
        }
        context_blob = {
            "currency": currency,
            "profile": profile.model_dump() if profile else None,
            "current_routine_steps": [
                {
                    "slot": s.slot,
                    "slot_label": s.slot_label,
                    "status": s.status,
                    "product_id": s.product_id,
                    "name": s.name,
                    "display_price": s.display_price,
                    "usage_time": s.usage_time,
                    "match_reasons": s.match_reasons,
                    "data_limitations": s.data_limitations,
                }
                for s in (routine.steps if routine else [])
            ],
            "shelf_disliked": [it["name"] for it in shelf if it["status"] == "disliked"],
            "shelf_using": [it["name"] for it in shelf if it["status"] == "using"],
            "verified_catalog_proposal": local_proposal.model_dump() if local_proposal else None,
        }
        sys_prompt = (
            "Ты — RoutineMatch AI, вежливый помощник по уходу и косметике. Отвечай на русском языке, кратко и по делу.\n"
            "Правила:\n"
            "- Опирайся ТОЛЬКО на переданный контекст каталога и рутины; никогда не выдумывай товары, цены или составы.\n"
            "- Все суммы пиши только в валюте пользователя (" + currency + ").\n"
            "- Не обещай «полностью безопасно» / «лечит» / «точно подойдёт» и не угадывай оттенки макияжа.\n"
            "- Если данных не хватает или запрос неоднозначен — задай 1–2 конкретных уточняющих вопроса.\n"
            "- Если в контексте есть `verified_catalog_proposal`, кратко объясни его пользователю и напомни нажать кнопку «Применить».\n"
            f"Контекст:\n{json.dumps(context_blob, ensure_ascii=False)}"
        )

        messages: list[dict[str, str]] = [{"role": "system", "content": sys_prompt}]
        for m in history[-8:]:
            if m["role"] in ("user", "assistant"):
                messages.append({"role": m["role"], "content": m["content"]})
        messages.append({"role": "user", "content": user_text})

        with httpx.Client(timeout=settings.llm_timeout_seconds) as client:
            resp = client.post(
                url,
                headers=headers,
                json={"model": settings.llm_model, "messages": messages, "temperature": 0.3},
            )
            resp.raise_for_status()
            data = resp.json()
            return (data["choices"][0]["message"].get("content") or "").strip()

    def respond(
        self,
        user_text: str,
        history: list[dict[str, Any]],
        profile: Optional[UserProfile],
        routine: Optional[RoutineResponse],
        shelf: list[dict[str, Any]],
        currency: CurrencyCode,
    ) -> dict[str, Any]:
        """Return assistant reply, honest `ai_source`, and optional catalog-grounded proposal."""
        local_reply, proposal = self._build_local_reply_and_proposal(
            user_text=user_text,
            profile=profile,
            routine=routine,
            shelf=shelf,
            currency=currency,
        )

        if settings.llm_configured:
            try:
                llm_text = self._try_llm_reply(
                    user_text=user_text,
                    history=history,
                    profile=profile,
                    routine=routine,
                    shelf=shelf,
                    local_proposal=proposal,
                    currency=currency,
                )
                if llm_text:
                    return {
                        "content": llm_text,
                        "ai_source": "llm",
                        "proposal": proposal.model_dump() if proposal else None,
                    }
            except Exception as exc:
                err_prefix = (
                    f"Внешняя ИИ-модель сейчас недоступна ({type(exc).__name__}). "
                    "Ваш диалог сохранён — можно повторить отправку позже."
                )
                if proposal:
                    content = (
                        f"{err_prefix}\n\nНиже подготовлен расчёт локальным подбором по каталогу:\n{local_reply}"
                    )
                else:
                    content = f"{err_prefix}\n\n{local_reply}"
                return {
                    "content": content,
                    "ai_source": "llm_unavailable",
                    "proposal": proposal.model_dump() if proposal else None,
                }

        # Honest local mode when no external LLM key is configured on server
        return {
            "content": local_reply,
            "ai_source": "local_catalog_helper",
            "proposal": proposal.model_dump() if proposal else None,
        }
