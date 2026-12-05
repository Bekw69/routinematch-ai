"""Ingredient interaction engine (conflicts, synergies, and explicit unknown-composition notices)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Sequence

from app.catalog import ProductCatalog
from app.models import IngredientInteraction, Product, ResolvedOwnedProduct


CONFLICT_RU: dict[str, dict[str, str]] = {
    "retinol_aha": {
        "title": "Ретинол + гликолевая кислота (AHA): риск раздражения",
        "explanation": "Совместное нанесение ретинола и AHA повышает риск сухости, шелушения и ослабления барьера кожи.",
        "resolution": "Замените кислотный тонер на мягкий увлажняющий или разведите активы по разным вечерам с базовым кремом.",
    },
    "retinol_bha": {
        "title": "Ретинол + салициловая кислота (BHA) в один приём",
        "explanation": "Сочетание BHA и ретинола в одном вечернем слое часто усиливает сухость и раздражение.",
        "resolution": "Перенесите BHA на утро (в очищении) или чередуйте по вечерам, добавив базовый крем с церамидами.",
    },
    "retinol_bpo": {
        "title": "Ретинол + бензоилпероксид в одном слое",
        "explanation": "Бензоилпероксид может окислять стандартный ретинол при одновременном нанесении и усиливать сухость.",
        "resolution": "Используйте очищение с бензоилпероксидом утром, а ретинол — отдельно вечером.",
    },
    "vitc_bpo": {
        "title": "Витамин C + бензоилпероксид в один приём",
        "explanation": "Бензоилпероксид способен окислять L-аскорбиновую кислоту, снижая эффект антиоксиданта.",
        "resolution": "Разведите средства по времени (утро/вечер) или выберите ниацинамид / азелаиновую кислоту.",
    },
    "aha_bha_stack": {
        "title": "Два кислотных эксфолианта (AHA + BHA) одновременно",
        "explanation": "Наслоение отдельных кислотных средств в одном шаге повышает риск гиперчувствительности кожи.",
        "resolution": "Оставьте один эксфолиант или чередуйте их через день.",
    },
    "vitc_aha": {
        "title": "Витамин C + AHA в одном приёме",
        "explanation": "Сочетание двух кислых формул подряд может вызывать пощипывание, особенно на чувствительной коже.",
        "resolution": "Оставьте витамин C на утро (под SPF), а AHA — только на вечер.",
    },
    "vitc_retinol": {
        "title": "Витамин C + ретинол в один приём",
        "explanation": "Одновременное нанесение двух выраженных активов увеличивает нагрузку на кожу.",
        "resolution": "Наносите витамин C утром перед SPF, а ретинол — вечером перед увлажняющим кремом.",
    },
    "sulfates_keratin": {
        "title": "Сульфаты + кератиновый/восстанавливающий уход",
        "explanation": "Жёсткие сульфатные ПАВ быстрее смывают разглаживающий эффект и оттенок окрашенных волос.",
        "resolution": "Выберите бессульфатный шампунь для более мягкого очищения.",
    },
}

SYNERGY_RU: dict[str, dict[str, str]] = {
    "vitc_spf": {
        "title": "Витамин C + SPF утром",
        "explanation": "Антиоксидант дополняет дневную фотозащиту от свободных радикалов.",
    },
    "retinol_ceramides": {
        "title": "Ретинол + церамиды",
        "explanation": "Крем с церамидами смягчает сухость и помогает коже комфортнее адаптироваться к ретинолу.",
    },
    "bha_niacinamide": {
        "title": "Салициловая кислота + ниацинамид",
        "explanation": "BHA работает в порах, а ниацинамид помогает регулировать блеск и уменьшать покраснения.",
    },
    "ha_ceramides": {
        "title": "Гиалуроновая кислота + церамиды",
        "explanation": "Увлажнитель притягивает влагу, а липиды помогают удерживать её в коже.",
    },
    "azelaic_niacinamide": {
        "title": "Азелаиновая кислота + ниацинамид",
        "explanation": "Мягкая связка для выравнивания тона и ухода при покраснениях без ретиноидов.",
    },
    "centella_panthenol": {
        "title": "Центелла + пантенол",
        "explanation": "Спокойная восстанавливающая пара для чувствительной или перегруженной кожи.",
    },
    "bond_argan": {
        "title": "Восстановление связей + аргановое масло",
        "explanation": "Укрепляющий уход работает по длине, а лёгкое масло сглаживает кутикулу и пушистость.",
    },
    "ketoconazole_zinc": {
        "title": "Кетоконазол + ниацинамид для кожи головы",
        "explanation": "Сочетание против шелушения и для комфорта кожи головы.",
    },
}


@dataclass
class RoutineItemRef:
    product_id: str
    name: str
    domain: str
    category: str
    usage_time: str
    key_ingredients: list[str]
    is_owned: bool = False
    ingredients_known: bool = True


def product_to_ref(p: Product) -> RoutineItemRef:
    return RoutineItemRef(
        product_id=p.id,
        name=p.name,
        domain=p.domain,
        category=p.category,
        usage_time=p.usage_time,
        key_ingredients=list(p.key_ingredients),
        is_owned=False,
        ingredients_known=True,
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
        ingredients_known=o.ingredients_known,
    )


def _extract_windows(usage_time: str) -> set[str]:
    u = usage_time.upper()
    windows: set[str] = set()
    if "AM" in u or "УТР" in u:
        windows.add("AM")
    if "PM" in u or "ВЕЧЕР" in u or "НОЧ" in u:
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
    """Checks ingredient conflicts, synergies, and reports unknown compositions honestly."""

    def __init__(self, catalog: ProductCatalog):
        self.catalog = catalog
        self.conflict_rules: list[dict] = catalog.rules.get("conflicts", [])
        self.synergy_rules: list[dict] = catalog.rules.get("synergies", [])

    def check_pair_conflict(
        self,
        item_a: RoutineItemRef,
        item_b: RoutineItemRef,
    ) -> list[IngredientInteraction]:
        if item_a.product_id == item_b.product_id or item_a.domain != item_b.domain:
            return []
        if not item_a.ingredients_known or not item_b.ingredients_known:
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
            loc = CONFLICT_RU.get(rule["id"], {})
            found.append(
                IngredientInteraction(
                    rule_id=rule["id"],
                    kind="conflict",
                    severity=rule.get("severity", "medium"),
                    title=loc.get("title", rule["title"]),
                    products=[item_a.name, item_b.name],
                    ingredients=[x, y],
                    explanation=loc.get("explanation", rule["explanation"]),
                    resolution=loc.get("resolution", rule.get("resolution")),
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
        conflicts: list[IngredientInteraction] = []
        synergies: list[IngredientInteraction] = []
        seen_conflict_keys: set[tuple[str, tuple[str, ...]]] = set()
        seen_synergy_rules: set[str] = set()

        n = len(items)
        for i in range(n):
            for j in range(i + 1, n):
                a, b = items[i], items[j]
                if a.domain != b.domain or not a.ingredients_known or not b.ingredients_known:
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
                        loc = SYNERGY_RU.get(rule["id"], {})
                        synergies.append(
                            IngredientInteraction(
                                rule_id=rule["id"],
                                kind="synergy",
                                severity="info",
                                title=loc.get("title", rule["title"]),
                                products=[a.name, b.name],
                                ingredients=[x, y],
                                explanation=loc.get("explanation", rule["explanation"]),
                                resolution=None,
                            )
                        )

        all_skincare_ings: set[str] = set()
        has_sunscreen = False
        unknown_items: list[str] = []
        for item in items:
            if not item.ingredients_known:
                unknown_items.append(item.name)
            if item.domain == "skincare":
                if item.ingredients_known:
                    all_skincare_ings.update(item.key_ingredients)
                if item.category == "sunscreen":
                    has_sunscreen = True

        warnings: list[str] = []
        if unknown_items:
            names = ", ".join(unknown_items)
            warnings.append(
                f"Состав средств без привязки к каталогу ({names}) не указан — совместимость активов для них не проверялась."
            )
        if "retinol" in all_skincare_ings:
            if not has_sunscreen:
                warnings.append(
                    "В рутине есть ретинол без солнцезащитного средства — при использовании ретиноидов важно добавить дневной SPF 30+."
                )
            else:
                warnings.append(
                    "Рекомендация по ретинолу: вводите постепенно 2–3 вечера в неделю и наносите SPF утром."
                )
        if "aha_glycolic" in all_skincare_ings and not has_sunscreen:
            warnings.append(
                "Гликолевая кислота (AHA) повышает чувствительность к солнцу — при возможности добавьте дневной SPF."
            )
        if "benzoyl_peroxide" in all_skincare_ings:
            warnings.append(
                "Бензоилпероксид может обесцвечивать цветные полотенца и наволочки — тщательно смывайте средство."
            )

        return conflicts, synergies, warnings
