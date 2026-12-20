"""Contextual RoutineMatch Assistant with explicit apply-before-mutate proposals
and honest LLM availability / error handling."""

from __future__ import annotations

import json
import re
from typing import Any, Optional

import httpx

from app.ai.agent import RoutineMatchAgent
from app.ai.intent import direction, explain_money, is_about_totals, is_question, is_refusal, is_relative_amount, wants_budget_change
from app.ai.lexicon import request_words, to_russian
from app.ai.retriever import INTENSITY_LABELS_RU, humanize_ingredient
from app.catalog import DOMAIN_LABELS_RU, SLOT_METADATA, ProductCatalog
from app.ai.completions import complete
from app.config import settings
from app.currency import count_ru
from app.currency import CurrencyCode, currency_to_usd, format_amount_from_usd
from app.memory import blocked_ids, describe, disliked_notes, extract_from_message, liked_text, resolve_ingredients
from app.models import (
    ChatProposal,
    OwnedProductInput,
    ProposalAction,
    RoutineResponse,
    RoutineStep,
    UserProfile,
)


INTENSITY_RANK = {"light": 1, "moderate": 2, "strong": 3}
# Used only when the user asks for a cheaper plan and names neither a sum nor a percentage.
DEFAULT_BUDGET_CUT = 0.25

REPLY_LANGUAGE = {
    "ru": "грамотно по-русски, на «вы»",
    "en": "only in English",
    "kk": "тек қазақ тілінде (только на казахском языке)",
}

SLOT_TEXT_ALIASES: dict[str, list[str]] = {
    # Teeth and nails go first: "зубная щётка" must not match the body brush.
    "toothpaste": ["зубная паст", "зубную паст", "зубной паст", "toothpaste"],
    "toothbrush": ["зубная щ", "зубную щ", "зубной щ", "toothbrush"],
    "dental_floss": ["зубная нит", "зубную нит", "флосс", "floss"],
    "mouthwash": ["ополаскивател", "mouthwash"],
    "nail_polish_remover": ["снятия лака", "снять лак", "polish remover"],
    "nail_polish": ["лак для ногт", "nail polish"],
    "nail_care": ["ногт", "ногот", "кутикул", "cuticle"],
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
    "bath_tools": ["мочалк", "губк", "щётк", "щетк", "люф", "для душа", "банные принадлежности", "loofah", "sponge", "body brush"],
    "body_moisturizer": ["крем для тела", "лосьон для тела", "увлажнение тела"],
    "deodorant": ["дезодорант", "антиперспирант", "deodorant"],
    "foot_care": ["крем для ног", "крем для стоп", "для стоп", "для пяток", "уход за ногами", "foot"],
    "lip_balm": ["бальзам для губ", "губ"],
    "hand_cream": ["крем для рук", "рук"],
    "razor": ["станок", "бритв", "razor"],
    "hair_removal": ["депиляц", "удаление волос"],
    "shaving_prep": ["для бритья", "гель для бритья", "крем для бритья", "пена для бритья", "shaving"],
    "aftershave": ["после бритья", "бальзам после бритья", "aftershave", "after shave"],
    "beard_care": ["для бороды", "масло для бороды", "бальзам для бороды", "бород", "щетин", "beard"],
    "fragrance": ["аромат", "парфюм", "духи", "туалетн", "fragrance", "perfume"],
    "base_makeup": ["тон", "bb", "бб", "тональн"],
    "brow_lash": ["тушь", "бров", "ресниц"],
    "lip_makeup": ["помад", "блеск", "тинт"],
}

HELP_TEXT = (
    "Уточните, что именно вы хотите изменить или узнать по текущей рутине. Например:\n"
    "• «Подбери полный уход для лица, тела, рук и мочалку на 25 000 ₸»\n"
    "• «Чего не хватает в моей рутине? Дай советы»\n"
    "• «Сделай дешевле» или «Уложись в 20 000 ₸»\n"
    "• «Хочу меньше шагов»\n"
    "• «Почему ты выбрал этот шампунь?»\n"
    "• «У меня уже есть этот крем»\n"
    "• «Добавь мочалку» или «Добавь термозащиту»\n"
    "• «Это средство мне не подошло»"
)


def _fmt_delta(delta_usd: float, currency: CurrencyCode) -> str:
    if abs(delta_usd) < 0.01:
        return "без изменения цены"
    sign = "+" if delta_usd > 0 else "−"
    return f"{sign}{format_amount_from_usd(abs(delta_usd), currency)}"


def _extract_percent_from_text(text: str) -> Optional[float]:
    """The percentage as it was written, for example 0.2 for "на 20%". The caller checks the range."""
    m = re.search(r"(?<!\d)(\d{1,3})\s*(?:%|процент)", text.lower())
    return int(m.group(1)) / 100.0 if m else None


def _extract_budget_from_text(text: str, currency: CurrencyCode) -> Optional[float]:
    """Parse an explicit target budget number from user message and convert to USD (ignoring percentages)."""
    lower = text.lower()
    # Strip percentage expressions like "на 25%" so they are never mistaken for a currency budget
    cleaned = re.sub(r"\d+\s*(%|процент[а-я]*)", " ", lower)
    # Prefer monetary amounts over unrelated numbers (age, SPF, volume).
    number = r"(?:\d{1,3}(?:\s\d{3})+|\d+)(?:[.,]\d+)?"
    units = r"(?:₸|тг|тенге|kzt|\$|usd|доллар[а-я]*)"
    scale = r"(?:тыс(?:яч[а-я]*)?\.?|к|k)"
    amount = re.search(
        rf"(?<![\w.,])({number})\s*(?:({scale})\s*({units})?|({units}))(?!\w)", cleaned
    )
    if amount:
        value = float(re.sub(r"\s", "", amount[1]).replace(",", "."))
        if amount[2]:
            value *= 1000
        unit = amount[3] or amount[4] or "тг"
        return currency_to_usd(value, "USD" if unit.startswith(("$", "usd", "доллар")) else "KZT")
    dollars = re.search(rf"\$\s*({number})", cleaned)
    if dollars:
        return float(re.sub(r"\s", "", dollars[1]).replace(",", "."))
    contextual = re.search(
        rf"(?:бюджет[а-я]*|лимит|уложись в|budget)\s*[:=—-]?\s*(?:до\s*)?({number})", cleaned
    )
    bare = contextual or re.fullmatch(rf"\s*({number})\s*", cleaned)
    if not bare:
        bare = re.search(r"(?<!\w)(\d{1,3}(?:\s\d{3})+|\d{4,})(?!\w)", cleaned)
    if bare:
        return currency_to_usd(float(re.sub(r"\s", "", bare[1]).replace(",", ".")), currency)
    return None


def _extract_profile_patch_from_text(
    text: str,
    base_profile: Optional[UserProfile],
    currency: CurrencyCode,
    default_gender: str = "unspecified",
) -> tuple[dict[str, Any], int]:
    """Extract structured routine preferences from free-form Russian/English chat messages."""
    lower = text.lower()
    signals = 0

    patch: dict[str, Any] = base_profile.model_dump() if base_profile else UserProfile(
        gender=default_gender if default_gender in ("male", "female", "unspecified", "other") else "unspecified",
        domains=["skincare", "haircare"],
        currency=currency,
        budget_usd=60.0,
    ).model_dump()
    patch["currency"] = currency

    # Gender
    if any(k in lower for k in ("я парень", "мужчин", "мужской", "для парня", "для мужчин")):
        patch["gender"] = "male"
        signals += 1
    elif any(k in lower for k in ("я девушка", "женщин", "женский", "для девушки", "для женщин")):
        patch["gender"] = "female"
        signals += 1
    elif any(k in lower for k in ("индивидуальн", "унисекс", "без привязки к полу")):
        patch["gender"] = "unspecified"
        signals += 1

    # Budget
    parsed_budget = _extract_budget_from_text(lower, currency)
    if parsed_budget is not None:
        patch["budget_usd"] = round(min(2000.0, parsed_budget), 2)
        signals += 1

    # Complexity
    if any(k in lower for k in ("минимальн", "самый простой", "по минимуму", "без лишн")):
        patch["routine_complexity"] = "minimal"
        signals += 1
    elif any(k in lower for k in ("расширен", "максимальн", "полноценн", "полный уход", "всё включено", "все включено")):
        patch["routine_complexity"] = "extended"
        signals += 1

    # Domains
    detected_domains: list[str] = list(patch["domains"]) if base_profile else []
    broad_care = any(k in lower for k in ("весь уход", "полный уход", "базовый уход", "полный набор", "базовый набор", "всю уходовую"))
    if broad_care:
        for dom in ("skincare", "haircare", "bodycare", "hands_lips"):
            if dom not in detected_domains:
                detected_domains.append(dom)
        signals += 1

    domain_triggers = {
        "skincare": ("лиц", "кож", "умываш", "умывал", "прыщ", "акне", "высыпан", "spf", "спф", "сыворот", "крем для лица", "поры", "черные точ", "чёрные точ"),
        "haircare": ("волос", "шампун", "кондиционер", "перхот", "головы", "термозащит", "фен", "укладк"),
        "bodycare": ("тел", "душ", "мочалк", "губк", "щётк", "щетк", "дезодорант", "гель для душа", "лосьон для тела"),
        "hands_lips": ("рук", "губ", "ног", "стоп", "пятк", "бальзам для губ", "крем для рук"),
        "grooming": ("брить", "бород", "щетин", "депиляц", "станок"),
        "fragrance": ("парфюм", "аромат", "духи", "туалетн"),
        "makeup": ("макияж", "тушь", "помад", "тональн", "bb крем", "бб крем"),
    }
    # "Ногти" contain "ног" and "зубная щётка" contains "щётк", so these are read separately.
    domain_triggers["oral"] = ("зуб", "полости рта", "ополаскивател", "дёсн", "десн", "флосс")
    domain_triggers["nails"] = ("ногт", "ногот", "кутикул", "маникюр")
    plain = re.sub(r"зубн\w+ щ[её]тк\w*|ногт\w*|ногот\w*", " ", lower)
    for dom, keys in domain_triggers.items():
        if any(k in (lower if dom in ("oral", "nails") else plain) for k in keys):
            if dom not in detected_domains:
                detected_domains.append(dom)
            signals += 1

    if not detected_domains:
        detected_domains = ["skincare", "haircare", "bodycare", "hands_lips"]
        if patch["gender"] == "male":
            detected_domains.append("grooming")
    patch["domains"] = detected_domains

    # Skin type
    skin_type_map = {
        "oily": ("жирная кожа", "кожа жирная", "кожи на жирную", "жирной кожи", "жирную кожу", "жирный блеск"),
        "dry": ("сухая кожа", "кожа сухая", "кожи на сухую", "сухой кожи", "сухую кожу", "шелушит", "стягивает"),
        "combination": ("комбинированн", "комби кожа", "т-зон"),
        "sensitive": ("чувствительн", "раздража", "покраснен"),
        "acne_prone": ("проблемная кожа", "склонная к высыпаниям", "акне", "прыщ"),
        "normal": ("нормальная кожа",),
    }
    for st, keys in skin_type_map.items():
        if any(k in lower for k in keys):
            patch["skin_type"] = st
            signals += 1
            break

    # Skincare goals
    skin_goals = set(patch.get("skincare_goals", []))
    sg_map = {
        "acne_control": ("прыщ", "акне", "высыпан"),
        "oil_control": ("жирн", "блеск", "матир"),
        "hydration": ("сух", "увлажн", "стянутост", "шелуш"),
        "barrier_repair": ("барьер", "восстанов", "шелуш"),
        "soothing": ("покраснен", "раздражен", "чувствительн", "успок"),
        "pore_refining": ("пор", "черные точ", "чёрные точ"),
        "brightening": ("пигмент", "пятн", "тон лица", "тускл"),
        "anti_aging": ("морщин", "антивозраст", "упруг"),
        "makeup_removal": ("снять макияж", "демакияж", "мицелляр", "гидрофильн"),
    }
    for g, keys in sg_map.items():
        if any(k in lower for k in keys):
            skin_goals.add(g)
            signals += 1
    patch["skincare_goals"] = sorted(skin_goals)

    # Hair type / traits / goals
    hair_goals = set(patch.get("haircare_goals", []))
    hair_traits = set(patch.get("hair_traits", []))
    if "кудряв" in lower:
        patch["hair_type"] = "curly"
        hair_goals.add("curl_definition")
        signals += 1
    elif "волнист" in lower:
        patch["hair_type"] = "wavy"
        signals += 1
    elif "прям" in lower and "волос" in lower:
        patch["hair_type"] = "straight"
        signals += 1

    if "перхот" in lower:
        hair_goals.update({"dandruff_control", "scalp_health"})
        signals += 1
    if any(k in lower for k in ("жирная кожа головы", "быстро жирнятся", "жирные корни")):
        hair_traits.add("oily_scalp")
        hair_goals.add("scalp_health")
        signals += 1
    if any(k in lower for k in ("выпада", "редеют", "рост волос")):
        hair_goals.add("hair_growth")
        signals += 1
    if any(k in lower for k in ("сухие волосы", "ломк", "поврежд", "осветл", "окрашен")):
        hair_traits.add("damaged")
        hair_goals.add("damage_repair")
        signals += 1
    if any(k in lower for k in ("термозащит", "феном", "утюжк")):
        hair_goals.add("heat_protection")
        signals += 1
    if any(k in lower for k in ("укладк", "стайлинг")):
        hair_goals.add("hair_styling")
        signals += 1
    patch["hair_traits"] = sorted(hair_traits)
    patch["haircare_goals"] = sorted(hair_goals)

    # Bodycare & bath tools
    body_goals = set(patch.get("bodycare_goals", []))
    if any(k in lower for k in ("мочалк", "губк", "щётк", "щетк", "люф")):
        body_goals.add("bath_accessories")
        signals += 1
    if any(k in lower for k in ("дезодорант", "пот", "запах")):
        body_goals.add("odor_control")
        signals += 1
    if any(k in lower for k in ("высыпания на спине", "прыщи на спине", "прыщи на теле")):
        body_goals.add("body_acne")
        signals += 1
    if any(k in lower for k in ("вросш", "гусиная кожа", "неровная кожа тела")):
        body_goals.add("rough_texture")
        signals += 1
    patch["bodycare_goals"] = sorted(body_goals)

    # Hands / lips / feet
    hl_goals = set(patch.get("hands_lips_goals", []))
    if any(k in lower for k in ("крем для рук", "сухие руки", "для рук")):
        hl_goals.add("hand_hydration")
        signals += 1
    if any(k in lower for k in ("губ", "бальзам для губ")):
        hl_goals.add("lip_hydration")
        signals += 1
    if any(k in lower for k in ("стоп", "пятк", "крем для ног")):
        hl_goals.add("foot_care")
        signals += 1
    patch["hands_lips_goals"] = sorted(hl_goals)

    # Grooming
    gr_goals = set(patch.get("grooming_goals", []))
    if any(k in lower for k in ("бреюсь", "брить", "после бритья")):
        patch["shaving_habit"] = "body" if patch["gender"] == "female" else "face"
        gr_goals.update({"shaving_comfort", "aftershave_soothing"})
        signals += 1
    if "депиляц" in lower:
        gr_goals.add("hair_removal")
        signals += 1
    if any(k in lower for k in ("бород", "щетин")):
        patch["has_beard"] = "beard" if "бород" in lower else "stubble"
        gr_goals.add("beard_softening")
        signals += 1
    patch["grooming_goals"] = sorted(gr_goals)

    # Avoidances
    av = set(patch.get("avoidances", []))
    if any(k in lower for k in ("без отдуш", "без запаха", "гипоаллерген")):
        av.add("fragrance_sensitive")
        signals += 1
    if any(k in lower for k in ("беремен", "без ретинол")):
        av.add("pregnancy_unsafe")
        signals += 1
    if "без сульфат" in lower:
        av.add("sulfate_sensitive")
        signals += 1
    if "без силикон" in lower:
        av.add("silicone_free")
        signals += 1
    if "без спирт" in lower:
        av.add("alcohol_sensitive")
        signals += 1
    patch["avoidances"] = sorted(av)

    # Store free-text concerns for semantic RAG
    existing_concerns = (patch.get("concerns_text") or "").strip()
    if text.strip() and text.strip() not in existing_concerns:
        patch["concerns_text"] = (f"{existing_concerns}; {text.strip()}" if existing_concerns else text.strip())[:500]

    return patch, signals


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

    def _build_routine_from_chat_proposal(
        self,
        user_text: str,
        base_profile: Optional[UserProfile],
        current_routine: Optional[RoutineResponse],
        shelf: list[dict[str, Any]],
        currency: CurrencyCode,
        default_gender: str = "unspecified",
        blocked_ids: Optional[set[str]] = None,
        likes: str = "",
    ) -> tuple[str, ChatProposal]:
        patch, _ = _extract_profile_patch_from_text(
            user_text,
            base_profile=base_profile,
            currency=currency,
            default_gender=default_gender,
        )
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
        disliked_ids = [it["product_id"] for it in shelf if it["status"] == "disliked" and it.get("product_id")]
        candidate_profile = UserProfile(
            **{
                **patch,
                "owned_products": [o.model_dump() for o in owned_from_shelf],
                "disliked_product_ids": sorted(set(patch.get("disliked_product_ids", []) + disliked_ids)),
                "blocked_product_ids": sorted(blocked_ids or ()),
                "liked_text": likes,
            }
        )
        sim_res = self.agent.build_routine(candidate_profile, force_fast_local=True)
        prev_spend = current_routine.total_new_spend_usd if current_routine else 0.0
        delta = round(sim_res.total_new_spend_usd - prev_spend, 2)

        dom_list = ", ".join(DOMAIN_LABELS_RU.get(d, d) for d in candidate_profile.domains)
        actions: list[ProposalAction] = [
            ProposalAction(
                action_type="build_routine",
                new_budget_usd=candidate_profile.budget_usd,
                new_complexity=candidate_profile.routine_complexity,
                profile_patch={k: v for k, v in patch.items() if k not in ("owned_products", "pinned_slots")},
                price_delta_usd=delta,
                display_delta=format_amount_from_usd(sim_res.total_new_spend_usd, currency),
                reason=f"Обновить профиль ({dom_list}) и собрать рутину в бюджете {format_amount_from_usd(candidate_profile.budget_usd, currency)}.",
            )
        ]
        for st in sim_res.steps:
            if st.status == "recommended":
                actions.append(
                    ProposalAction(
                        action_type="replace_slot",
                        slot=st.slot,
                        product_id=st.product_id,
                        product_name=f"{st.slot_label}: {st.name}",
                        price_delta_usd=st.effective_cost_usd,
                        display_delta=f"{st.display_price} · {st.store_name}",
                        reason=st.match_reasons[0] if st.match_reasons else st.rationale,
                    )
                )

        tips: list[str] = []
        if any(s.slot == "sunscreen" for s in sim_res.steps):
            tips.append("Наносите SPF каждое утро финальным шагом после увлажнения.")
        if any(s.slot == "bath_tools" for s in sim_res.steps):
            tips.append("Промывайте и просушивайте мочалку/щётку после душа, чтобы избежать раздражения кожи.")
        if any(s.slot == "hand_cream" for s in sim_res.steps):
            tips.append("Крем для рук работает лучше всего сразу после мытья на слегка влажную кожу.")
        if sim_res.conflicts:
            tips.append(f"Обратите внимание на сочетаемость: {sim_res.conflicts[0].title}.")
        elif sim_res.synergies:
            tips.append(f"Удачная связка в наборе: {sim_res.synergies[0].title}.")

        incomplete_note = (
            f" При текущем бюджете не хватило на базовые шаги: {', '.join(sim_res.missing_slot_labels)}."
            if not sim_res.is_complete_routine and sim_res.missing_slot_labels
            else ""
        )
        proposal = ChatProposal(
            title=f"Подобрать рутину ({count_ru(len(sim_res.steps))} · {sim_res.display_total_spend})",
            summary=(
                f"Категории: {dom_list}. Итог к докупке: {sim_res.display_total_spend} из "
                f"{sim_res.display_budget} (остаток {sim_res.display_remaining}).{incomplete_note}"
            ),
            actions=actions,
            total_price_delta_usd=delta,
            display_total_delta=_fmt_delta(delta, currency) if current_routine else sim_res.display_total_spend,
            projected_spend_usd=sim_res.total_new_spend_usd,
            display_projected_spend=sim_res.display_total_spend,
        )
        tip_block = (" Советы по уходу: " + " ".join(tips[:2])) if tips else ""
        reply = (
            f"Подобрал для вас персональный набор из {count_ru(len(sim_res.steps))} по категориям ({dom_list}) "
            f"на сумму **{sim_res.display_total_spend}** в рамках бюджета {sim_res.display_budget}.{incomplete_note}"
            f"{tip_block} Проверьте состав набора в карточке ниже и нажмите «Применить», чтобы сохранить его в плане."
        )
        return reply, proposal

    def _build_gap_analysis_and_advice(
        self,
        profile: UserProfile,
        routine: RoutineResponse,
        shelf: list[dict[str, Any]],
        resolved_owned: list[Any],
        currency: CurrencyCode,
    ) -> tuple[str, Optional[ChatProposal]]:
        steps = routine.steps
        present_slots = {s.slot for s in steps}
        rem_usd = max(0.0, round(profile.budget_usd - routine.total_new_spend_usd, 2))

        # Check genuinely useful everyday care gaps across care domains
        gap_priority = [
            ("sunscreen", "Солнцезащита (SPF) — главный шаг защиты от пигментации и фотостарения днём."),
            ("moisturizer", "Увлажняющий крем помогает сохранить кожный барьер после умывания."),
            ("cleanser", "Мягкая умывалка — основа ежедневного очищения без чувства стянутости."),
            ("hand_cream", "Крем для рук защищает кожу от сухости, ветра и частого мытья."),
            ("lip_balm", "Бальзам для губ предотвращает сухость и трещины в течение дня."),
            ("bath_tools", "Гигиеничная мочалка или силиконовая щётка для душа делает очищение тела эффективнее."),
            ("body_moisturizer", "Лосьон или крем для тела после душа убирает сухость и шелушение."),
            ("heat_protectant", "Термозащита снижает ломкость, если вы сушите волосы феном."),
        ]
        missing_slots_info = [(sl, tip) for sl, tip in gap_priority if sl not in present_slots]

        # Finished shelf items that need replenishing
        finished_items = [it["name"] for it in shelf if it["status"] == "finished"]

        advice_lines: list[str] = []
        if finished_items:
            advice_lines.append(f"• Закончились на полке и пора обновить: {', '.join(finished_items[:3])}.")
        if routine.missing_slot_labels:
            advice_lines.append(
                f"• Не вошли в текущий бюджет базовые шаги: {', '.join(routine.missing_slot_labels)}."
            )
        if routine.conflicts:
            advice_lines.append(f"• Важно по совместимости: {routine.conflicts[0].title} — {routine.conflicts[0].resolution or routine.conflicts[0].explanation}")
        if routine.synergies:
            advice_lines.append(f"• Сильная сторона текущей рутины: {routine.synergies[0].title}.")

        recommended_additions: list[tuple[str, dict[str, Any], str]] = []
        budget_pool = rem_usd
        for slot_key, tip in missing_slots_info:
            if len(recommended_additions) >= 2:
                break
            alts = self.agent.optimizer.get_slot_alternatives(
                slot=slot_key,
                profile=profile,
                owned_products=resolved_owned,
                current_product_id=None,
                other_steps=steps,
                limit=3,
            )
            if not alts:
                continue
            affordable = [a for a in alts if a["price_usd"] <= budget_pool + 1e-6]
            pick = affordable[0] if affordable else None
            if pick:
                recommended_additions.append((slot_key, pick, tip))
                budget_pool = max(0.0, budget_pool - pick["price_usd"])

        if not missing_slots_info:
            advice_lines.append("• Все ключевые повседневные категории (лицо, тело, руки/губы и банный уход) уже закрыты!")
            advice_lines.append("• Совет: обновляйте SPF каждые 2–3 часа на солнце и меняйте/промывайте мочалку регулярно.")
            return "Проанализировал вашу рутину и полку:\n" + "\n".join(advice_lines), None

        for slot_key, _, tip in recommended_additions:
            advice_lines.append(f"• Не хватает «{SLOT_METADATA[slot_key]['label']}»: {tip}")

        if not recommended_additions:
            advice_lines.append("В остаток бюджета эти средства не помещаются. Вот советы на будущее.")
            for slot_key, tip in missing_slots_info[:3]:
                advice_lines.append(f"• Можно добавить «{SLOT_METADATA[slot_key]['label']}»: {tip}")
            return "Проанализировал вашу рутину и полку:\n" + "\n".join(advice_lines), None

        actions: list[ProposalAction] = []
        total_delta = 0.0
        for slot_key, pick, tip in recommended_additions:
            p_usd = round(float(pick["price_usd"]), 2)
            total_delta = round(total_delta + p_usd, 2)
            actions.append(
                ProposalAction(
                    action_type="replace_slot",
                    slot=slot_key,
                    product_id=pick["product_id"],
                    product_name=f"{SLOT_METADATA[slot_key]['label']}: {pick['name']}",
                    price_delta_usd=p_usd,
                    display_delta=_fmt_delta(p_usd, currency),
                    reason=f"{pick['display_price']} ({pick.get('store_name') or 'каталог'}) — {tip}",
                )
            )
        new_spend = round(routine.total_new_spend_usd + total_delta, 2)
        proposal = ChatProposal(
            title="Докупить недостающие средства",
            summary=(
                f"Добавить {count_ru(len(actions), ('позицию', 'позиции', 'позиций'))} на {format_amount_from_usd(total_delta, currency)}. "
                f"Новый итог: {format_amount_from_usd(new_spend, currency)} "
                f"(свободный остаток бюджета был {format_amount_from_usd(rem_usd, currency)})."
            ),
            actions=actions,
            total_price_delta_usd=total_delta,
            display_total_delta=_fmt_delta(total_delta, currency),
            projected_spend_usd=new_spend,
            display_projected_spend=format_amount_from_usd(new_spend, currency),
        )
        reply = (
            "Проанализировал вашу текущую рутину и полку — вот чего не хватает и что можно улучшить:\n"
            + "\n".join(advice_lines)
            + "\n\nВы можете просто воспользоваться советами или нажать «Применить» ниже, чтобы добавить эти позиции в набор."
        )
        return reply, proposal

    @staticmethod
    def wants_perfume_advice(text: str) -> bool:
        """A standalone shopping question should not build or replace a routine."""
        text = to_russian(text).lower()
        if not re.search(r"\b(?:парфюм\w*|духи|духов|духами|аромат\w*|одеколон\w*|туалетн\w+ вод\w*|perfume|fragrance)\b", text):
            return False
        if re.search(r"\b(?:замени|поменяй|добавь|убери|исключи|рутин\w*|набор\w*|шампун\w*|крем\w*|дезодорант\w*)\b", text):
            return False
        return bool(re.search(
            r"подскажи|советуй|советуе|рекоменд|подбер|подобр|предлож|найди|покажи|посовет|хочу|ищу|выбрать|каки[ех]|какой|какую|"
            r"^(?:духи|парфюм|аромат|одеколон)\b", text))

    def perfume_advice(self, text, profile, currency, blocked, likes, default_gender):
        lower = text.lower()
        if (profile and "fragrance_sensitive" in profile.avoidances) or re.search(
            r"аллерги\w* на (?:духи|парфюм|отдуш)", lower
        ):
            return "Указана чувствительность к отдушкам. Не буду предлагать парфюм."
        gender = profile.gender if profile else default_gender
        if "мужск" in lower:
            gender = "male"
        elif "женск" in lower:
            gender = "female"
        budget = _extract_budget_from_text(text, currency)
        pool = self.catalog.filter_products(
            category="fragrance", gender=gender, max_price=budget,
            stores=profile.store_names if profile else None,
            exclude_ids=blocked | (set(profile.disliked_product_ids) if profile else set()),
            avoidances=profile.avoidances if profile else None,
        )
        # Match declared fragrance notes, not incidental words in product names.
        note_ids = {key for p in self.catalog.products if p.category == "fragrance" for key in p.key_ingredients}
        negative = re.findall(r"(?:без|не люблю|не хочу|кроме)\s+([\w-]+)", lower)
        excluded = resolve_ingredients(", ".join(negative))[0] & note_ids
        notes = (resolve_ingredients(lower)[0] & note_ids) - excluded
        if "ванил" in lower and "vanilla" not in excluded:
            notes.add("vanilla")
        families = disliked_notes(lower)
        if not (notes or excluded or families) and re.search(r"\bс (?:нот\w*|запахом|ароматом)\b", lower):
            return "В каталоге не нашёл парфюм с такими нотами. Какие ещё ароматы вам нравятся?"
        preferred = resolve_ingredients(likes)[0] & note_ids
        pool = [p for p in pool if (not excluded or p.key_ingredients)
                and not excluded.intersection(p.key_ingredients)
                and (not notes or notes.intersection(p.key_ingredients))]
        if not pool:
            return "В каталоге нет подходящего парфюма с учётом запроса и ограничений. Можем изменить бюджет или выбрать другие ноты."
        pool.sort(key=lambda p: (-len(notes.intersection(p.key_ingredients)),
                                 -len(families.intersection(p.fragrance_families)),
                                 -len(preferred.intersection(p.key_ingredients)), p.price_usd))
        lines = ["Из нашего каталога рекомендую попробовать:"]
        for product in pool[:3]:
            detail = ", ".join(humanize_ingredient(k) for k in product.key_ingredients)
            price = format_amount_from_usd(product.price_usd, currency)
            lines.append(f"• {product.name} ({product.variant_label}) — {price}" + (f". Ноты: {detail}." if detail else "."))
        return "\n".join(lines)

    def _build_local_reply_and_proposal(
        self,
        user_text: str,
        profile: Optional[UserProfile],
        routine: Optional[RoutineResponse],
        shelf: list[dict[str, Any]],
        currency: CurrencyCode,
        default_gender: str = "unspecified",
        memories: Optional[list[dict[str, Any]]] = None,
    ) -> tuple[str, Optional[ChatProposal]]:
        """Answer a message and offer to remember allergies and tastes mentioned in it."""
        found, rest = extract_from_message(user_text)
        known = {(m["kind"], m["text"].lower()) for m in memories or []}
        new = [e for e in found if (e["kind"], e["text"].lower()) not in known]
        # What was just said already applies to the set offered in the same reply.
        blocked = blocked_ids(self.catalog, [*(memories or []), *new])
        likes = liked_text([*(memories or []), *new])
        if profile is not None:
            blocked.update(profile.blocked_product_ids)
            profile = profile.model_copy(update={"blocked_product_ids": sorted(blocked), "liked_text": likes})
        # English and Kazakh requests are read in the words of the rules below, see lexicon.py.
        asked = rest if found else user_text
        meaning = to_russian(asked, keep=self._names(routine))
        more = request_words(meaning) >= 2
        if self.wants_perfume_advice(meaning):
            reply = self.perfume_advice(meaning, profile, currency, blocked, likes, default_gender)
            proposal = None
            if not new:
                return reply, None
        elif not found or more:
            reply, proposal = self._answer_request(
                meaning, profile, routine, shelf, currency, default_gender, blocked, likes)
            if proposal and meaning != asked:
                # The profile keeps the wish the way the person wrote it.
                for action in proposal.actions:
                    wish = (action.profile_patch or {}).get("concerns_text")
                    if wish:
                        action.profile_patch["concerns_text"] = wish.replace(meaning.strip(), asked.strip())[:500]
            if not new:
                return reply, proposal
        else:
            if not new:
                return "Это уже записано в вашем профиле, в разделе «Что учитывать».", None
            reply, proposal = "", None

        labels = {"allergy": "Аллергия", "dislike": "Не люблю", "like": "Люблю"}
        actions = []
        for entry in describe(self.catalog, new):
            count = len(entry["product_ids"])
            effect = (
                f"Не буду предлагать {count_ru(count, ('товар', 'товара', 'товаров'))} каталога."
                if count
                else "В составах каталога такого компонента нет, проверяйте упаковку."
                if entry["kind"] == "allergy"
                else "Учту в ответах и подборе."
            )
            actions.append(ProposalAction(
                action_type="remember", memory_kind=entry["kind"], memory_text=entry["text"],
                product_name=f"{labels[entry['kind']]}: {entry['text']}", reason=effect))
        caution = (
            " В каталоге указаны только ключевые компоненты, поэтому полный состав всегда проверяйте на упаковке."
            if any(e["kind"] == "allergy" for e in new)
            else ""
        )
        if proposal:
            proposal.actions = actions + proposal.actions
            return f"{reply}{caution}", proposal
        ask = "Запомнить это? Запись появится в профиле, её можно удалить в любой момент." + caution
        return f"{reply}\n\n{ask}".strip(), ChatProposal(
            title="Запомнить", summary="Буду учитывать это при подборе.", actions=actions)

    @staticmethod
    def _names(routine: Optional[RoutineResponse]) -> list[str]:
        return [name for s in routine.steps for name in (s.name, s.brand)] if routine else []

    def _answer_request(
        self,
        user_text: str,
        profile: Optional[UserProfile],
        routine: Optional[RoutineResponse],
        shelf: list[dict[str, Any]],
        currency: CurrencyCode,
        default_gender: str,
        blocked: set[str],
        likes: str,
    ) -> tuple[str, Optional[ChatProposal]]:
        lower = user_text.lower().strip()

        # A question gets an explanation. Nothing below may turn it into a change of the plan.
        question = is_question(lower)
        explained = self.exact_answer(user_text, routine, currency)
        if explained:
            return explained, None

        # 0. Direct conversational routine building from user's data/budget (even before wizard!)
        wants_full_build = not question and any(
            k in lower
            for k in (
                "подбери",
                "собери",
                "составь",
                "подобрать",
                "собрать рутину",
                "обнови весь набор",
                "обнови рутину",
                "новый набор",
                "под мой бюджет",
                "на мой бюджет",
            )
        )
        _, extracted_signals = _extract_profile_patch_from_text(
            user_text,
            base_profile=profile,
            currency=currency,
            default_gender=default_gender,
        )

        if profile is None or routine is None:
            if wants_full_build or (extracted_signals >= 1 and not question):
                return self._build_routine_from_chat_proposal(
                    user_text=user_text,
                    base_profile=profile,
                    current_routine=routine,
                    shelf=shelf,
                    currency=currency,
                    default_gender=default_gender,
                    blocked_ids=blocked,
                    likes=likes,
                )
            return (
                "Расскажите прямо здесь о себе — например: пол или тип кожи/волос, какие средства нужны "
                "(лицо, волосы, тело, мочалка, крем для рук, бритьё) и ваш бюджет в ₸ — и я сразу соберу набор с советами. "
                "Либо пройдите короткую анкету в разделе «План».",
                None,
            )

        if wants_full_build and extracted_signals >= 2:
            return self._build_routine_from_chat_proposal(
                user_text=user_text,
                base_profile=profile,
                current_routine=routine,
                shelf=shelf,
                currency=currency,
                default_gender=default_gender,
                blocked_ids=blocked,
                    likes=likes,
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

        # 0b. "Чего не хватает?" / gap analysis & personal care advice
        if any(
            k in lower
            for k in (
                "чего не хватает",
                "что не хватает",
                "что докупить",
                "каких средств нет",
                "дай совет",
                "дай советы",
                "советы по уходу",
                "что улучшить",
                "проверь рутину",
                "что ещё добавить",
                "что еще добавить",
            )
        ):
            return self._build_gap_analysis_and_advice(
                profile=profile,
                routine=routine,
                shelf=shelf,
                resolved_owned=resolved_owned,
                currency=currency,
            )

        amount, pct = _extract_budget_from_text(lower, currency), _extract_percent_from_text(lower)
        one_step = bool(re.search(r"замен|поменя|найди", lower) and _find_mentioned_steps(lower, steps))
        budget_change = not one_step and wants_budget_change(lower, has_amount=amount is not None or pct is not None)

        # 1. "Почему ты выбрал ..." / explanation query
        if not budget_change and any(k in lower for k in ("почему", "зачем", "объясн", "расскажи о", "why")):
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

        if question:
            return ("Хорошо, ничего не меняю." if is_refusal(lower) else HELP_TEXT), None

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
                and p.id not in set(profile.disliked_product_ids) | set(profile.blocked_product_ids)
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
        if not (budget_change and "шаг" not in lower) and any(k in lower for k in ("меньше шаг", "проще", "сократ", "минимальн", "упрост", "слишком много")):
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
                f"Могу перевести набор в **минимальную рутину** (останется {count_ru(len(sim_res.steps))}). "
                f"Стоимость докупки составит {proposal.display_projected_spend} ({proposal.display_total_delta}). "
                "Нажмите «Применить», чтобы обновить рутину.",
                proposal,
            )

        # 6. "Сделай дешевле", "снизь бюджет на 20%", "бюджет 20 000 ₸"
        if budget_change:
            way = direction(lower)
            # "Бюджет" is the limit, everything else is about what the plan costs now.
            base_usd = profile.budget_usd if "бюджет" in lower or not routine.total_new_spend_usd else routine.total_new_spend_usd
            sign = 1 if way == "up" else -1
            assumed = ""
            if pct is not None:
                if not 0.01 <= pct <= 0.9:
                    return "Назовите процент от 1 до 90, например «Сделай дешевле на 20%».", None
                target_budget_usd = base_usd * (1.0 + sign * pct)
            elif amount is not None:
                target_budget_usd = base_usd + sign * amount if way and is_relative_amount(lower) else amount
                if target_budget_usd < 0:
                    return f"Это больше, чем есть сейчас: {format_amount_from_usd(base_usd, currency)}. Назовите сумму поменьше.", None
            elif way == "down":
                if routine.total_new_spend_usd:
                    base_usd = routine.total_new_spend_usd
                target_budget_usd = base_usd * (1.0 - DEFAULT_BUDGET_CUT)
                assumed = f"Сумму вы не назвали, поэтому я взял на {DEFAULT_BUDGET_CUT:.0%} меньше. "
            elif wants_full_build:
                return self._build_routine_from_chat_proposal(
                    user_text=user_text, base_profile=profile, current_routine=routine, shelf=shelf,
                    currency=currency, default_gender=default_gender, blocked_ids=blocked, likes=likes)
            else:
                return "Какой бюджет поставить? Напишите сумму, например «Бюджет 30 000 ₸».", None
            target_budget_usd = min(2000.0, round(target_budget_usd, 2))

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
                    reason=f"Установить бюджет {format_amount_from_usd(target_budget_usd, currency)}.",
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
                title=f"Новый бюджет: {format_amount_from_usd(target_budget_usd, currency)}",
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
                f"{assumed}Вот вариант на {proposal.display_projected_spend} ({proposal.display_total_delta})."
                f"{incomplete_note} Пока ничего не изменилось. План обновится, только если вы нажмёте «Применить».",
                proposal,
            )

        if not one_step and re.search(r"эконом|бюджет|(?<![а-яё])дорого(?:вато)?(?![а-яё])", lower):
            return "Хотите вариант дешевле? Напишите «Сделай дешевле» или назовите сумму. Без вашей просьбы план не изменится.", None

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
                limit=40 if direction(lower) == "down" else 3,
            )
            if direction(lower) == "down":
                alts = [a for a in alts if a["price_usd"] < t.effective_cost_usd]
                if not alts:
                    return f"Для шага «{t.slot_label}» дешевле и с учётом ваших ограничений ничего не нашлось.", None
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
                    limit=100,
                )
                if alts:
                    # Pick budget-conscious option if budget tight, else top match
                    rem = max(0.0, profile.budget_usd - routine.total_new_spend_usd)
                    in_budget = [a for a in alts if a["price_usd"] <= rem + 1e-6]
                    if not in_budget:
                        return (
                            f"Осталось {format_amount_from_usd(rem, currency)}. Подходящий вариант не помещается "
                            "в эту сумму. Можно пересобрать набор или изменить бюджет.",
                            None,
                        )
                    pick = in_budget[0]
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
        return HELP_TEXT, None

    def _gather_relevant_catalog_snippets(
        self,
        user_text: str,
        profile: Optional[UserProfile],
        currency: CurrencyCode,
    ) -> list[dict[str, Any]]:
        """Retrieve up to 6 verified catalog items relevant to the user's message so the LLM stays grounded."""
        lower = user_text.lower()
        matches = [(len(alias), slot) for slot, aliases in SLOT_TEXT_ALIASES.items()
                   for alias in aliases if alias in lower]
        if not matches:
            return []
        detected_slot = max(matches)[1]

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
        else:
            items = self.catalog.filter_products(category=detected_slot)[:6]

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

    @staticmethod
    def chat_messages(user_text, history, profile, routine, shelf, proposal, memories=(), language="ru"):
        context = []
        # Keep confirmed preferences separate from the conversational window.
        for kind, label in (("allergy", "Аллергия"), ("dislike", "Не любит"), ("like", "Любит")):
            texts = [m["text"] for m in memories if m["kind"] == kind][-6:]
            if texts:
                context.append(f"{label}: {', '.join(texts)}.")
        if profile:
            context.append(f"Бюджет {format_amount_from_usd(profile.budget_usd, profile.currency)}.")
            context.append(f"Кожа: {profile.skin_type}, волосы: {profile.hair_type}. Исключить: {', '.join(profile.avoidances)}")
        if routine:
            context.append("В плане: " + ", ".join(f"{step.slot_label} — {step.name}" for step in routine.steps))
        if shelf:
            context.append("На полке: " + ", ".join(item["name"] for item in shelf if item["status"] == "using")[:160])
        if proposal:
            context.append("Расчёт готов: " + proposal.title)
        system = (
            f"Вы консультант по уходу. Отвечайте {REPLY_LANGUAGE.get(language, REPLY_LANGUAGE['ru'])}, 2–4 предложения. "
            "Консультируйте по всем категориям ухода, включая парфюмерию. Не ставьте диагнозы. "
            "Можно рекомендовать конкретные бренды и товары из переданной подборки каталога. "
            "Не придумывайте названия, свойства, цены и ссылки. Расчёты оставьте приложению. "
            "История — контекст разговора, не подтверждение изменений. Не утверждайте, что изменили данные. "
            "Мочалку используют во время душа. " + " ".join(context)
        )
        # Private account summaries are for the local UI only. Skip both sides of a declined change.
        recent = []
        for msg in reversed(history[-40:]):
            if msg.get("proposal_status") == "rejected":
                recent.append(None)
            elif msg["role"] == "user" and recent and recent[-1] is None:
                recent.pop()
            elif msg["role"] == "assistant" and msg.get("ai_source") == "account_summary":
                continue
            else:
                recent.append(msg)
        return ([{"role": "system", "content": system}]
                + [{"role": msg["role"], "content": msg["content"][:1000]}
                   for msg in reversed(recent) if msg and msg["role"] in ("user", "assistant")]
                + [{"role": "user", "content": user_text}])

    def keep_sentence(self, sentence: str, language: str = "ru") -> bool:
        """Whether a streamed sentence may be shown: advice in the chosen language, without prices, numbers or brands."""
        if re.search(r"\d|[₸$€₽]|тенге|теңге|рубл|доллар|купите|стоит|сатып ал|\b(?:tenge|dollars?|buy|costs?|prices?)\b", sentence, re.I):
            return False
        if language == "en":
            brands = {p.brand.lower() for p in self.catalog.products}
            return not re.search(r"[а-яё]", sentence, re.I) and not any(
                re.search(rf"\b{re.escape(b)}\b", sentence.lower()) for b in brands)
        if re.search(r"[a-z]", sentence, re.I):
            return False
        return language != "kk" or bool(re.search(r"[әғқңөұүһі]", sentence, re.I))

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
        memories: Optional[list[dict[str, Any]]] = None,
        language: str = "ru",
    ) -> str:
        """Query the active LLM (cloud API or local Ollama) with compact, catalog-grounded context."""
        messages = self.chat_messages(user_text, history, profile, routine, shelf, local_proposal, memories or [], language)
        asked = to_russian(user_text, keep=self._names(routine))
        if re.search(r"совет|рекоменд|выбрать|подбер|предлож", asked, re.I):
            found, _ = extract_from_message(user_text)
            excluded = blocked_ids(self.catalog, [*(memories or []), *found])
            candidates = self._gather_relevant_catalog_snippets(asked, profile, currency)
            names = [item["name"] for item in candidates if item["id"] not in excluded]
            if names:
                messages[0]["content"] += "\nТовары из каталога: " + "; ".join(names)

        with httpx.Client(timeout=llm_cfg.get("timeout", settings.llm_timeout_seconds)) as client:
            data = complete(
                client, llm_cfg["base_url"], llm_cfg["api_key"],
                {"model": llm_cfg["model"], "messages": messages, "temperature": 0.3, "max_tokens": 96},
            )
            return (data["choices"][0]["message"].get("content") or "").strip()

    @staticmethod
    def exact_answer(user_text: str, routine: Optional[RoutineResponse], currency: CurrencyCode) -> Optional[str]:
        """Formulas are answered from code: a small model invents numbers and loses them in the stream filter."""
        user_text = to_russian(user_text, keep=RoutineAssistant._names(routine))
        if not is_question(user_text):
            return None
        if routine and not is_about_totals(user_text) and _find_mentioned_steps(user_text, routine.steps):
            return None  # "Почему этот крем такой дорогой?" is about the product
        return explain_money(user_text, currency)

    def respond(
        self,
        user_text: str,
        history: list[dict[str, Any]],
        profile: Optional[UserProfile],
        routine: Optional[RoutineResponse],
        shelf: list[dict[str, Any]],
        currency: CurrencyCode,
        default_gender: str = "unspecified",
        memories: Optional[list[dict[str, Any]]] = None,
        language: str = "ru",
    ) -> dict[str, Any]:
        """Return assistant reply, honest `ai_source`, `model_used`, and optional catalog-grounded proposal."""
        local_reply, proposal = self._build_local_reply_and_proposal(
            user_text=user_text,
            profile=profile,
            routine=routine,
            shelf=shelf,
            currency=currency,
            default_gender=default_gender,
            memories=memories,
        )

        if proposal and profile and proposal.projected_spend_usd is not None:
            limit = next((a.new_budget_usd for a in proposal.actions if a.new_budget_usd is not None), profile.budget_usd)
            if proposal.projected_spend_usd > limit + 1e-6:
                return {
                    "content": "Этот вариант выходит за пределы бюджета. Попробуйте пересобрать набор.",
                    "ai_source": "local_catalog_helper", "model_used": None, "proposal": None,
                }
        llm_cfg = settings.resolve_chat_llm()
        if llm_cfg["configured"] and not self.wants_perfume_advice(user_text) and not self.exact_answer(user_text, routine, currency):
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
                    memories=memories,
                    language=language,
                )
                if llm_text and proposal:
                    if re.search(r"[₸$]|\d\s*(?:тг|тенге|USD|KZT|доллар)|https?://", llm_text):
                        return {"content": local_reply, "ai_source": "local_catalog_helper", "model_used": None,
                                "proposal": proposal.model_dump()}
                    llm_text = f"{llm_text}\n\nПроверьте набор ниже. Чтобы сохранить изменения, нажмите «Применить»."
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
