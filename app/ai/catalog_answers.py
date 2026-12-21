"""Questions about what the catalog has.

"Какие мужские ароматы на зиму?", "а на вечер?", "покажи все", "есть ли зубная паста?" are answered here from
the catalog, with product cards, instead of a few cheapest products or a model that only sees a short list.
"""

from __future__ import annotations

import re
from typing import Any, Optional

from app.ai.lexicon import to_russian
from app.ai.retriever import GOAL_LABELS_RU, humanize_ingredient
from app.catalog import SLOT_METADATA
from app.currency import format_amount_from_usd
from app.memory import blocked_ids, extract_from_message, resolve_ingredients

# Word stems of notes in Russian, English and Kazakh. "кож" is left out: it means skin.
NOTE_WORDS = {
    "ванил": "vanilla", "vanill": "vanilla", "табак": "tobacco", "темекі": "tobacco", "tobacco": "tobacco",
    "кожан": "leather", "leather": "leather", "кофе": "coffee", "кофей": "coffee", "coffee": "coffee",
    "шоколад": "cocoa", "какао": "cocoa", "chocolate": "cocoa", "cocoa": "cocoa", "карамел": "caramel", "caramel": "caramel",
    "роз": "rose", "rose": "rose", "раушан": "rose", "жасмин": "jasmine", "jasmine": "jasmine",
    "лаванд": "lavender", "lavender": "lavender", "сандал": "sandalwood", "sandal": "sandalwood", "кедр": "cedar", "cedar": "cedar",
    "пачул": "patchouli", "patchouli": "patchouli", "мускус": "musk", "musk": "musk", "бергамот": "bergamot", "bergamot": "bergamot",
    "амбр": "amber", "amber": "amber", "тонк": "tonka", "tonka": "tonka", "ирис": "iris", "iris": "iris",
    "пион": "peony", "peony": "peony", "тубероз": "tuberose", "tuberose": "tuberose", "гардени": "gardenia", "gardenia": "gardenia",
    "яблок": "apple", "apple": "apple", "мят": "mint", "mint": "mint", "морск": "sea_salt", "sea": "sea_salt",
    "ветивер": "vetiver", "vetiver": "vetiver", "кардамон": "cardamom", "cardamom": "cardamom", "кориц": "cinnamon",
    "cinnamon": "cinnamon", "перец": "pepper", "перч": "pepper", "pepper": "pepper", "нероли": "orange_blossom",
    "флёрдоранж": "orange_blossom", "флердоранж": "orange_blossom", "грейпфрут": "grapefruit", "grapefruit": "grapefruit",
    "лимон": "lemon", "lemon": "lemon", "пралине": "praline", "praline": "praline", "шалфе": "sage", "sage": "sage",
    "юдзу": "yuzu", "yuzu": "yuzu", "чай": "green_tea", "tea": "green_tea",
}
FAMILY_WORDS = {
    "цветоч": "floral", "floral": "floral", "flower": "floral", "гүл": "floral", "древес": "woody", "wood": "woody", "ағаш": "woody",
    "цитрус": "citrus", "citrus": "citrus", "свеж": "fresh", "fresh": "fresh", "сергек": "fresh", "сладк": "gourmand",
    "sweet": "gourmand", "тәтті": "gourmand", "гурман": "gourmand", "восточн": "oriental", "пряны": "oriental",
    "oriental": "oriental", "spicy": "oriental", "шығыс": "oriental", "мускусн": "clean_musk",
}
# Warm notes stay longer and sound better in the cold.
WARM_NOTES = {"vanilla", "tonka", "amber", "cocoa", "caramel", "coffee", "praline", "tobacco", "leather", "patchouli",
              "cinnamon", "cardamom", "sandalwood", "pepper"}
FRESH_FAMILIES = {"fresh", "citrus"}

SEASON = {"cold": r"зим|холод|осен|мороз|winter|autumn|fall|cold|қыс|күз|суық",
          "warm": r"лет|жар|весн|тепл|summer|spring|hot|жаз|көктем|ыстық"}
OCCASION = {"evening": r"вечер|свидан|праздн|выход|ресторан|evening|date|party|night|кеш|той",
            "daily_office": r"офис|работ|кажд\w* день|ежедневн|учеб|универ|office|work|daily|every ?day|school|жұмыс|күнделікті|оқу",
            "sport_casual": r"спорт|прогулк|зал\b|sport|gym|walk|серуен"}
INTRO = {
    "cold": "Для зимы подходят тёплые и плотные ароматы: ваниль, амбра, пряные и древесные ноты. На холоде они звучат дольше.",
    "warm": "Для лета подходят свежие и лёгкие ароматы: цитрусы, морские и зелёные ноты.",
    "evening": "На вечер подходят более насыщенные ароматы.",
    "daily_office": "Для офиса и на каждый день лучше спокойные ароматы, которые не мешают окружающим.",
    "sport_casual": "Для спорта и прогулок подходят лёгкие свежие ароматы.",
}
PERFUME = r"парфюм\w*|духи|духов|духами|аромат\w*|одеколон\w*|туалетн\w+ вод\w*|perfume|fragrance"
ALL = r"\bвсе\b|\bвсё\b|весь список|полный список|сколько|что есть|какие есть|какие у вас|\ball\b|every|барлық|бәрі"
MORE = r"\bещ[её]\b|другие|другой|\bmore\b|\bother\b|тағы|басқа"
OTHER_CATEGORY = r"шампун|крем|сыворот|умывал|тонер|тоник|паст|щ[её]тк|дезодорант|мочалк|бальзам|лак|помад|тушь|маск|гель|spf|спф"
SIZE = re.compile(r"[\s-]*(?:\d+(?:[.,]\d+)?\s*ml|-\s*\d+ml)\s*$", re.I)


def _gender(text: str) -> Optional[str]:
    if re.search(r"мужск|для мужчин|для него|для парн|для мужа|men\b|man\b|male|ер адам|ерлер", text):
        return "male"
    if re.search(r"женск|для женщин|для неё|для нее|для девуш|для жены|women|woman|female|әйел|қыз", text):
        return "female"
    return None


def _words(text: str) -> list[str]:
    return re.findall(r"[a-zа-яёәғқңөұүһі]+", text.lower())


def _pick(text: str, table: dict[str, str]) -> set[str]:
    return {value for word in _words(text) for stem, value in table.items() if word.startswith(stem)}


def _negated(text: str) -> str:
    """Words after "без", "не люблю", "кроме": notes to leave out."""
    return " ".join(re.findall(r"(?:без|не люблю|не хочу|кроме|without|no|except|сыз|сіз)\s+([\w-]+)", text.lower()))


def season_fit(product, season: str) -> float:
    families = product.fragrance_families or []
    primary = families[0] if families else ""
    warm = 2 * (primary in ("oriental", "gourmand")) + len(WARM_NOTES & set(product.key_ingredients)) \
        + (product.fragrance_intensity == "strong")
    fresh = 2 * (primary in FRESH_FAMILIES) + bool(FRESH_FAMILIES & set(families)) + (product.fragrance_intensity == "light")
    return warm - fresh if season == "cold" else fresh - warm


def wants_catalog_perfume(text: str) -> bool:
    lower = text.lower()
    return bool(re.search(PERFUME, lower)) and not re.search(
        r"\b(?:замени|поменяй|добавь|убери|исключи)\b|рутин|набор|" + OTHER_CATEGORY, lower)


def _follows_perfume(text: str, history: list[dict[str, Any]], catalog) -> bool:
    """"А какие на зиму?" after a talk about perfume."""
    lower = text.lower()
    if re.search(OTHER_CATEGORY, lower) or len(_words(lower)) > 12:
        return False
    asks = any(re.search(pattern, lower) for pattern in (*SEASON.values(), *OCCASION.values(), ALL, MORE)) \
        or _gender(lower) or _pick(lower, NOTE_WORDS) or _pick(lower, FAMILY_WORDS)
    if not asks:
        return False
    for message in reversed(history[-4:]):
        if message["role"] == "assistant":
            ids = message.get("product_ids") or []
            if ids and all(catalog.by_id.get(i) and catalog.by_id[i].domain == "fragrance" for i in ids):
                return True
        elif wants_catalog_perfume(to_russian(message["content"])):
            return True
    return False


def perfume_answer(catalog, text: str, profile, currency, blocked: set[str], likes: str = "",
                   default_gender: str = "unspecified", earlier: str = "") -> tuple[str, list[str]]:
    """Perfumes for the request. `earlier` is the previous request this one continues, such as "мужские"."""
    lower, before = text.lower(), earlier.lower()
    if (profile and "fragrance_sensitive" in profile.avoidances) or re.search(r"аллерги\w* на (?:духи|парфюм|отдуш)", lower):
        return "Указана чувствительность к отдушкам. Не буду предлагать парфюм.", []
    gender = _gender(lower) or _gender(before) or (profile.gender if profile else default_gender)
    from app.ai.assistant import _extract_budget_from_text  # the assistant imports this module

    budget = _extract_budget_from_text(text, currency)
    pool = catalog.filter_products(
        category="fragrance", gender=gender, max_price=budget,
        stores=profile.store_names if profile else None,
        exclude_ids=blocked | (set(profile.disliked_product_ids) if profile else set()),
    )
    excluded = _pick(_negated(lower), NOTE_WORDS) | (resolve_ingredients(_negated(lower))[0] & set(NOTE_WORDS.values()))
    asked_text = re.sub(r"(?:без|не люблю|не хочу|кроме|without|no|except)\s+[\w-]+", " ", lower)
    notes = _pick(asked_text, NOTE_WORDS) - excluded
    families = _pick(asked_text, FAMILY_WORDS)
    if not notes and not families and re.search(r"\bс (?:нот\w*|запахом|ароматом)\b|\bwith .*notes?\b", lower):
        return "В каталоге не нашёл парфюм с такими нотами. Какие ещё ароматы вам нравятся?", []
    season = next((key for key, pattern in SEASON.items() if re.search(pattern, lower)), None)
    occasion = next((key for key, pattern in OCCASION.items() if re.search(pattern, lower)), None)
    if not (season or occasion or notes or families):
        season = next((key for key, pattern in SEASON.items() if re.search(pattern, before)), None)
    liked = _pick(likes, NOTE_WORDS)

    pool = [p for p in pool if not excluded & set(p.key_ingredients)]
    if notes:
        pool = [p for p in pool if notes & set(p.key_ingredients)]
    if families:
        pool = [p for p in pool if families & set(p.fragrance_families)] or pool
    if not pool:
        if notes:
            return "В каталоге не нашёл парфюм с такими нотами. Какие ещё ароматы вам нравятся?", []
        return "В каталоге нет подходящего парфюма с учётом запроса и ограничений. Можем изменить бюджет или выбрать другие ноты.", []

    def score(p) -> float:
        value = 3 * len(notes & set(p.key_ingredients)) + 2 * len(families & set(p.fragrance_families))
        value += len(liked & set(p.key_ingredients)) + 0.5 * (p.rating - 4.5)
        if season:
            value += 1.5 * season_fit(p, season)
        if occasion:
            value += 2 * (occasion in p.fragrance_occasions)
            if occasion == "evening":
                value += p.fragrance_intensity == "strong"
            elif p.fragrance_intensity == "strong":
                value -= 1
        if gender in ("male", "female") and p.gender_focus != "unisex":
            value += 0.5
        return value

    # One line per perfume: the size that fits the budget best is shown, the card links to it.
    lines: dict[str, Any] = {}
    for p in sorted(pool, key=lambda p: (-score(p), p.price_usd)):
        lines.setdefault(SIZE.sub("", p.name).strip(), p)
    found = list(lines.values())
    every = bool(re.search(ALL, lower))
    shown = found[: 10 if every else 4]

    out = [INTRO[season or occasion]] if (season or occasion) else []
    title = {"male": "Мужские и унисекс ароматы из каталога", "female": "Женские и унисекс ароматы из каталога"}.get(
        gender, "Ароматы из каталога")
    if every and len(found) > len(shown):
        out.append(f"{title}: {len(found)}. Показываю {len(shown)} самых подходящих:")
    else:
        out.append(f"{title}:")
    for p in shown:
        traits = [GOAL_LABELS_RU[f] for f in p.fragrance_families[:1] if f in GOAL_LABELS_RU]
        traits += [humanize_ingredient(n) for n in p.key_ingredients[:3]]
        price = format_amount_from_usd(p.price_usd, currency)
        out.append(f"• {p.name} ({p.variant_label}) — {price}" + (f": {', '.join(traits)}." if traits else "."))
    if every and len(found) > len(shown):
        out.append("Остальные можно посмотреть в каталоге: «Полка» → «Добавить средство».")
    return "\n".join(out), [p.id for p in shown]


def _category(text: str) -> Optional[str]:
    from app.ai.assistant import SLOT_TEXT_ALIASES

    lower = text.lower()
    for slot, words in SLOT_TEXT_ALIASES.items():
        if slot != "fragrance" and any(w in lower for w in words if len(w) > 3):
            return slot
    return None


def category_answer(bot, text: str, profile, currency, blocked: set[str], default_gender: str) -> Optional[tuple[str, list[str]]]:
    """"Есть ли зубная паста?", "какие шампуни есть?": how many the catalog has and the ones that suit best."""
    lower = text.lower()
    if not re.search(r"есть ли|есть у вас|у вас есть|\bесть\b.*\?|на (?:этом )?сайте|в приложении|в каталоге|в магазин|в продаже|"
                     r"продаёт|продает|продаются|какие\b.*\bесть|что есть|покажи|найди|список|сколько", lower):
        return None
    if re.search(r"\b(?:замени|поменяй|добавь|убери|исключи|подбери|собери)\b|у меня есть|у меня уже", lower):
        return None
    slot = _category(lower)
    if not slot:
        return None
    gender = _gender(lower) or (profile.gender if profile else default_gender)
    pool = bot.catalog.filter_products(
        category=slot, gender=gender, stores=profile.store_names if profile else None,
        exclude_ids=blocked, avoidances=profile.avoidances if profile else None)
    label = SLOT_METADATA[slot]["label"]
    if not pool:
        return f"В каталоге нет средств категории «{label}» с учётом ваших ограничений.", []
    if profile:
        ranked = bot.agent.retriever.retrieve(profile=profile, owned_products=[], domain=SLOT_METADATA[slot]["domain"],
                                              category=slot, top_k=len(pool))
        allowed = {p.id for p in pool}
        order = [c.product for c in ranked if c.product.id in allowed]
    else:
        order = sorted(pool, key=lambda p: (-p.rating, p.price_usd))
    lines: dict[str, Any] = {}
    for p in order:
        lines.setdefault(SIZE.sub("", p.name).strip(), p)
    shown = list(lines.values())[:5]
    out = [f"В каталоге {len(pool)} {_plural(len(pool))} категории «{label}». "
           + ("Больше всего вам подходят:" if profile else "С самым высоким рейтингом:")]
    for p in shown:
        out.append(f"• {p.name} ({p.variant_label}) — {format_amount_from_usd(p.price_usd, currency)}.")
    return "\n".join(out), [p.id for p in shown]


def _plural(n: int) -> str:
    if n % 10 == 1 and n % 100 != 11:
        return "товар"
    return "товара" if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14 else "товаров"


def catalog_reply(bot, args: dict[str, Any]) -> Optional[dict[str, Any]]:
    """Answer a question about the catalog, or None to let the assistant answer."""
    text, history = args["user_text"], args["history"]
    found, rest = extract_from_message(text)
    if found:
        return None  # "люблю ваниль, посоветуй духи": the assistant also offers to remember it
    meaning = to_russian(text, keep=[p.name for p in bot.catalog.products])
    profile, currency = args["profile"], args["currency"]
    blocked = blocked_ids(bot.catalog, args["memories"])
    if profile:
        blocked |= set(profile.blocked_product_ids)
    blocked |= {i["product_id"] for i in args["shelf"] if i.get("status") == "disliked" and i.get("product_id")}
    likes = " ".join(m["text"] for m in args["memories"] if m["kind"] == "like")
    if wants_catalog_perfume(meaning) or _follows_perfume(meaning, history, bot.catalog):
        earlier = next((to_russian(m["content"]) for m in reversed(history[-4:]) if m["role"] == "user"), "")
        content, ids = perfume_answer(bot.catalog, meaning, profile, currency, blocked, likes,
                                      args.get("default_gender", "unspecified"), earlier)
    else:
        answered = category_answer(bot, meaning, profile, currency, blocked, args.get("default_gender", "unspecified"))
        if answered is None:
            return None
        content, ids = answered
    return dict(content=content, ai_source="local_catalog_helper", proposal=None, product_ids=ids)
