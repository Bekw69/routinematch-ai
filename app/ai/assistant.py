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
    "makeup_remover": ["снятие макияжа", "демакияж", "мицелляр", "гидрофильн", "бальзам для снятия", "makeup remover"],
    "cleanser": ["умывал", "очищен", "пенк", "гель для лица", "cleanser"],
    "moisturizer": ["крем для лица", "увлажняющ", "moisturizer", "крем"],
    "sunscreen": ["spf", "спф", "солнцезащит", "санскрин", "sunscreen"],
    "serum_treatment": ["сыворот", "актив", "ретинол", "serum"],
    "toner_exfoliant": ["тонер", "тоник", "кислот", "эксфолиант", "toner"],
    "shampoo": ["шампун", "shampoo"],
    "conditioner": ["кондиционер", "бальзам для волос", "conditioner"],
    "hair_treatment": ["маск", "масло для волос", "кожи головы", "hair mask"],
    "heat_protectant": ["термозащит", "перед феном", "heat protect", "утюж"],
    "hair_styling": ["укладк", "стайлинг", "лак для волос", "гель для укладки", "паста для волос", "styling"],
    "body_cleanser": ["гель для душа", "масло для душа", "очищение тела", "body wash"],
    "body_moisturizer": ["крем для тела", "лосьон для тела", "увлажнение тела"],
    "deodorant": ["дезодорант", "антиперспирант", "deodorant"],
    "foot_care": ["крем для ног", "крем для стоп", "для стоп", "для пяток", "уход за ногами", "foot"],
    "lip_balm": ["бальзам для губ", "губ"],
    "hand_cream": ["крем для рук", "рук"],
    "shaving_prep": ["для бритья", "гель для бритья", "крем для бритья", "пена для бритья", "shaving"],
    "aftershave": ["после бритья", "бальзам после бритья", "aftershave", "after shave"],
    "beard_care": ["для бороды", "масло для бороды", "бальзам для бороды", "бород", "щетин", "beard"],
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


def _extract_percent_from_text(text: str) -> Optional[float]:
    m = re.search(r"(\d{1,2})\s*(%|процент)", text.lower())
    if not m:
        return None
    pct = int(m.group(1))
    return pct / 100.0 if 5 <= pct <= 70 else None


def _extract_budget_from_text(text: str, currency: CurrencyCode) -> Optional[float]:
    """Parse an explicit target budget number from user message and convert to USD (ignoring percentages)."""
    lower = text.lower()
    # Strip percentage expressions like "на 25%" so they are never mistaken for a currency budget
    cleaned = re.sub(r"\d+\s*(%|процент[а-я]*)", " ", lower)
    # Match numbers like "20 000", "25000", "45$", "$40", "15000 тг"
    match = re.search(r"(\d[\d\s]{1,7}|\d+)(?:\s*(₸|тг|тенге|kzt|\$|usd|доллар[а-я]*))?", cleaned)
    if not match:
        return None
    raw_num = int(re.sub(r"\s+", "", match.group(1)))
    unit = (match.group(2) or "").strip()
    if raw_num <= 0:
        return None
    if unit.startswith(("$", "usd", "доллар")):
        return float(raw_num)
    if unit in ("₸", "тг", "тенге", "kzt"):
        return currency_to_usd(float(raw_num), "KZT")
    # Infer by magnitude when currency is KZT
    if currency == "KZT":
        if raw_num >= 1000:
            return currency_to_usd(float(raw_num), "KZT")
        return None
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
            parsed_pct = _extract_percent_from_text(lower)
            if parsed_target is not None and parsed_target < profile.budget_usd:
                target_budget_usd = max(5.0, parsed_target)
            elif parsed_pct is not None:
                base_usd = routine.total_new_spend_usd if routine.total_new_spend_usd > 0 else profile.budget_usd
                target_budget_usd = max(5.0, round(base_usd * (1.0 - parsed_pct), 1))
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

        # 7b. Add a missing category/slot explicitly requested by user ("добавь термозащиту", "добавь крем для ног", etc.)
        if any(k in lower for k in ("добав", "включ", "нужен ", "нужна ", "нужно ", "посоветуй ")):
            mentioned_slot: Optional[str] = None
            for slot_key, aliases in SLOT_TEXT_ALIASES.items():
                if slot_key in ("cleanser", "moisturizer", "lip_balm", "hand_cream"):
                    # Require longer/explicit phrases to avoid false positives on generic words
                    explicit_aliases = [a for a in aliases if len(a) >= 6]
                else:
                    explicit_aliases = aliases
                if any(a in lower for a in sorted(explicit_aliases, key=len, reverse=True)):
                    mentioned_slot = slot_key
                    break
            if mentioned_slot and mentioned_slot in SLOT_METADATA and not any(s.slot == mentioned_slot for s in steps):
                alts = self.agent.optimizer.get_slot_alternatives(
                    slot=mentioned_slot,
                    profile=profile,
                    owned_products=resolved_owned,
                    current_product_id=None,
                    other_steps=steps,
                    limit=3,
                )
                if alts:
                    # Pick budget-conscious option if budget tight, else top match
                    rem = max(0.0, profile.budget_usd - routine.total_new_spend_usd)
                    in_budget = [a for a in alts if a["price_usd"] <= rem + 1e-6]
                    pick = in_budget[0] if in_budget else alts[0]
                    delta = round(pick["price_usd"], 2)
                    new_spend = round(routine.total_new_spend_usd + delta, 2)
                    slot_label = SLOT_METADATA[mentioned_slot]["label"]
                    proposal = ChatProposal(
                        title=f"Добавить шаг «{slot_label}»",
                        summary=f"Добавить {pick['name']} ({pick['display_price']}) в текущую рутину.",
                        actions=[
                            ProposalAction(
                                action_type="replace_slot",
                                slot=mentioned_slot,
                                product_id=pick["product_id"],
                                product_name=pick["name"],
                                price_delta_usd=delta,
                                display_delta=_fmt_delta(delta, currency),
                                reason=", ".join(pick["match_reasons"][:2]) or f"Подобрано из каталога для категории «{slot_label}».",
                            )
                        ],
                        total_price_delta_usd=delta,
                        display_total_delta=_fmt_delta(delta, currency),
                        projected_spend_usd=new_spend,
                        display_projected_spend=format_amount_from_usd(new_spend, currency),
                    )
                    return (
                        f"Для категории «{slot_label}» могу добавить **{pick['name']}** ({pick['display_price']}). "
                        f"Итоговые расходы составят {proposal.display_projected_spend}. "
                        "Нажмите «Применить», чтобы включить средство в рутину.",
                        proposal,
                    )

        # 8. Clarifying / helpful fallback (never claims to be a live generative LLM!)
        return (
            "Уточните, что именно вы хотите изменить или узнать по текущей рутине. Например:\n"
            "• «Сделай дешевле» или «Уложись в 20 000 ₸»\n"
            "• «Хочу меньше шагов»\n"
            "• «Почему ты выбрал этот шампунь?»\n"
            "• «У меня уже есть этот крем»\n"
            "• «Добавь термозащиту» или «Добавь средство после бритья»\n"
            "• «Замени аромат на менее интенсивный»\n"
            "• «Это средство мне не подошло»",
            None,
        )

    def _gather_relevant_catalog_snippets(
        self,
        user_text: str,
        profile: Optional[UserProfile],
        currency: CurrencyCode,
    ) -> list[dict[str, Any]]:
        """Retrieve up to 6 verified catalog items relevant to the user's message so the LLM stays grounded."""
        lower = user_text.lower()
        detected_slot: Optional[str] = None
        for slot_key, aliases in SLOT_TEXT_ALIASES.items():
            if any(a in lower for a in sorted(aliases, key=len, reverse=True)):
                detected_slot = slot_key
                break

        items = []
        if profile is not None:
            cands = self.agent.retriever.retrieve(
                profile=profile,
                domain=SLOT_METADATA[detected_slot]["domain"] if detected_slot else None,
                category=detected_slot,
                extra_query=user_text,
                top_k=6,
            )
            items = [c.product for c in cands]
        if not items:
            items = self.catalog.filter_products(category=detected_slot, query=user_text if not detected_slot else None)[:6]

        return [
            {
                "id": p.id,
                "name": p.name,
                "brand": p.brand,
                "variant": p.variant_label or f"{p.size_ml} мл",
                "category": SLOT_METADATA[p.category]["label"],
                "price": format_amount_from_usd(p.price_usd, currency),
                "store": p.store_name,
                "ingredients": [humanize_ingredient(i) for i in p.key_ingredients[:4]],
            }
            for p in items[:6]
        ]

    def _try_llm_reply(
        self,
        llm_cfg: dict[str, Any],
        user_text: str,
        history: list[dict[str, Any]],
        profile: Optional[UserProfile],
        routine: Optional[RoutineResponse],
        shelf: list[dict[str, Any]],
        local_proposal: Optional[ChatProposal],
        currency: CurrencyCode,
    ) -> str:
        """Query the active LLM (cloud API or local Ollama) with compact, catalog-grounded context."""
        url = llm_cfg["base_url"].rstrip("/") + "/chat/completions"
        headers = {
            "Authorization": f"Bearer {llm_cfg['api_key']}",
            "Content-Type": "application/json",
        }

        lines: list[str] = []
        if profile:
            prof_bits = [
                f"имя: {profile.display_name}" if profile.display_name else "",
                f"пол: {profile.gender}" if profile.gender != "unspecified" else "",
                f"бюджет: {format_amount_from_usd(profile.budget_usd, currency)}",
                f"сложность: {profile.routine_complexity}",
                f"кожа: {profile.skin_type}" if profile.skin_type and profile.skin_type != "unknown" else "",
                f"волосы: {profile.hair_type}" if profile.hair_type and profile.hair_type != "unknown" else "",
                f"бритьё: {profile.shaving_habit}" if profile.shaving_habit not in ("unknown", "none") else "",
                f"борода: {profile.has_beard}" if profile.has_beard not in ("unknown", "no") else "",
                f"макияж: {profile.uses_makeup}" if profile.uses_makeup not in ("unknown", "no") else "",
                f"ограничения: {', '.join(profile.avoidances)}" if profile.avoidances else "",
            ]
            lines.append("Профиль: " + "; ".join(b for b in prof_bits if b))

        if routine and routine.steps:
            lines.append(f"Рутина ({routine.display_total_spend} из {routine.display_budget}):")
            for s in routine.steps[:12]:
                st_mark = "уже есть" if s.status == "owned" else s.display_price
                var_part = f" ({s.variant_label})" if s.variant_label else ""
                rsn = s.match_reasons[0] if s.match_reasons else ""
                lines.append(f"- {s.slot_label}: {s.name}{var_part} [{st_mark}; {s.usage_time}] {rsn}".strip())
            if routine.conflicts:
                lines.append("Конфликты: " + "; ".join(c.title for c in routine.conflicts[:3]))

        using_items = [it["name"] for it in shelf if it["status"] == "using"]
        disliked_items = [it["name"] for it in shelf if it["status"] == "disliked"]
        if using_items:
            lines.append("На полке (использует): " + ", ".join(using_items[:6]))
        if disliked_items:
            lines.append("Не подошли: " + ", ".join(disliked_items[:5]))

        snippets = self._gather_relevant_catalog_snippets(user_text, profile, currency)
        if snippets:
            lines.append("Релевантные товары каталога:")
            for sn in snippets[:5]:
                ings = ", ".join(sn["ingredients"][:3])
                lines.append(f"- {sn['name']} ({sn['variant']}) — {sn['price']}, {sn['store']}; {sn['category']}; состав: {ings}")

        if local_proposal:
            act_txt = "; ".join(
                f"{(a.old_product_name + ' -> ' if a.old_product_name else '')}{a.product_name or a.reason} ({a.display_delta})"
                for a in local_proposal.actions[:4]
            )
            lines.append(
                f"Черновик изменения для подтверждения: {local_proposal.title}. {local_proposal.summary} "
                f"Изменения: {act_txt}. Итог: {local_proposal.display_projected_spend}."
            )

        sys_prompt = (
            "Ты — RoutineMatch AI, дружелюбный персональный помощник по уходу за кожей, волосами, бритью, ароматам и косметике.\n"
            f"Отвечай живым, естественным русским языком, кратко (2–4 предложения), без копирования служебных заголовков. Цены указывай только в {currency}.\n"
            "Правила: используй ТОЛЬКО товары, цены и факты из контекста ниже; не придумывай средства или составы; "
            "не ставь диагнозов и не обещай «лечит» или «100% подойдёт»; универсальные средства подходят всем. "
            "Если в контексте есть черновик изменения для подтверждения, коротко объясни пользователю, что изменится и какая будет новая сумма, и попроси нажать кнопку «Применить» ниже.\n\n"
            + "\n".join(lines)
        )

        messages: list[dict[str, str]] = [{"role": "system", "content": sys_prompt}]
        for m in history[-4:]:
            if m["role"] in ("user", "assistant"):
                messages.append({"role": m["role"], "content": m["content"][:400]})
        messages.append({"role": "user", "content": user_text})

        with httpx.Client(timeout=llm_cfg.get("timeout", settings.llm_timeout_seconds)) as client:
            resp = client.post(
                url,
                headers=headers,
                json={
                    "model": llm_cfg["model"],
                    "messages": messages,
                    "temperature": 0.3,
                    "max_tokens": 240,
                },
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
        """Return assistant reply, honest `ai_source`, `model_used`, and optional catalog-grounded proposal."""
        local_reply, proposal = self._build_local_reply_and_proposal(
            user_text=user_text,
            profile=profile,
            routine=routine,
            shelf=shelf,
            currency=currency,
        )

        llm_cfg = settings.resolve_chat_llm()
        if llm_cfg["configured"]:
            provider = llm_cfg["provider"]
            try:
                llm_text = self._try_llm_reply(
                    llm_cfg=llm_cfg,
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
                        "ai_source": "llm_ollama" if provider == "ollama" else "llm",
                        "model_used": llm_cfg["model"],
                        "proposal": proposal.model_dump() if proposal else None,
                    }
            except Exception as exc:
                provider_label = f"Локальная модель ({llm_cfg['model']})" if provider == "ollama" else "Внешняя ИИ-модель"
                err_prefix = (
                    f"{provider_label} сейчас недоступна ({type(exc).__name__}). "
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
                    "model_used": llm_cfg["model"],
                    "proposal": proposal.model_dump() if proposal else None,
                }

        # Honest local mode when neither cloud key nor Ollama is running
        return {
            "content": local_reply,
            "ai_source": "local_catalog_helper",
            "model_used": None,
            "proposal": proposal.model_dump() if proposal else None,
        }
