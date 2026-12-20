"""What the user asked the app to remember: allergies, dislikes and likes.

Only ingredients named in the catalog can be checked. Catalog records list key ingredients,
not full compositions, so an allergy entry narrows the choice but never proves a product is safe.
"""

from __future__ import annotations

import re
from typing import Any, Iterable

from app.ai.retriever import INGREDIENT_LABELS_RU, humanize_ingredient
from app.catalog import ProductCatalog
from app.models import Product

# Words that name a whole family or a questionnaire restriction rather than one ingredient.
FAMILIES: list[tuple[tuple[str, ...], set[str], str | None]] = [
    (("отдуш", "парфюм", "ароматизатор", "fragrance"), set(), "fragrance_sensitive"),
    (("сульфат", "sulfate"), {"sulfates"}, "sulfate_sensitive"),
    (("силикон", "silicone"), set(), "silicone_free"),
    (("спирт", "алкогол", "alcohol"), set(), "alcohol_sensitive"),
    (("орех", "nut"), {"macadamia_oil", "shea_butter", "argan_oil"}, None),
    (("цитрус", "citrus"), {"bergamot", "grapefruit", "lemon", "yuzu", "orange_blossom"}, None),
    (("апельсин", "orange"), {"orange_blossom"}, None),
    (("мёд", "мед", "прополис", "пчел", "пчёл", "honey"), {"beeswax"}, None),
    (("шерст", "wool"), {"lanolin"}, None),
    (("аспирин", "салицил", "bha"), {"salicylic_acid"}, None),
    (("aha",), {"aha_glycolic", "lactic_acid", "citric_acid"}, None),
    (("алюмин",), {"aluminum_chlorohydrate", "aluminum_zirconium"}, None),
    (("цинк", "zinc"), {"zinc_oxide", "zinc_pca", "zinc_gluconate", "zinc_pyrithione"}, None),
    (("глютен", "овёс", "овес"), {"oat_extract"}, None),
    (("ретинол", "ретиноид", "ретинал"), {"retinol"}, None),
    (("кокос",), {"coconut_oil", "coco_glucoside"}, None),
    (("эфирн",), {"rosemary_oil", "tea_tree", "cedarwood_oil", "lavender", "bergamot", "mint"}, None),
    (("ши",), {"shea_butter"}, None),
    (("ромашк",), {"chamomile", "bisabolol"}, None),
]
SCENT_NOTES = {"цветоч": "floral", "древес": "woody", "цитрус": "citrus", "свеж": "fresh", "сладк": "gourmand", "восточн": "oriental", "мускус": "clean_musk"}
GENERIC = {
    "масло", "масла", "экстракт", "экстракты", "кислота", "кислоты", "кислоту", "кислот", "средства", "средство",
    "крем", "кремы", "вода", "запах", "запахи", "аромат", "ароматы", "без", "для", "все", "всё", "любые", "любой",
}
# Markers of what a product does not contain, or what it does, are not ingredients.
NOT_INGREDIENTS = {"sulfate_free", "bond_repair", "micelles", "antioxidants", "silicone_bristles", "recycled_mesh", "nylon_mesh", "soft_bristles"}
KINDS = ("allergy", "dislike", "like")


def _words(text: str) -> list[str]:
    return re.findall(r"[a-zа-яё0-9]+", text.lower())


def _stem(word: str) -> str:
    return word[: max(4, len(word) - 2)] if len(word) > 4 else word


def _starts(word: str, stem: str) -> bool:
    """Short stems need a whole word, so that "медь" is not honey."""
    return word.startswith(stem) if len(stem) > 3 else word in {stem, stem + "а", stem + "у", stem + "s"}


def _split(text: str) -> list[str]:
    return [part for part in re.split(r"[,;/]|\s+(?:и|или)\s+", text.lower()) if part.strip()]


def _match_labels(words: list[str]) -> set[str]:
    stems = [_stem(word) for word in words if word not in GENERIC and len(word) > 2]
    # "витамин с": a single letter has to match exactly, in either alphabet.
    letters = {word.translate(str.maketrans("се", "ce")) for word in words if len(word) == 1}
    exact: set[str] = set()
    loose: set[str] = set()
    for key, label in INGREDIENT_LABELS_RU.items():
        names = _words(label) + key.split("_")
        singles = {name for name in names if len(name) == 1}
        if key in NOT_INGREDIENTS or (letters and singles and not letters & singles):
            continue
        hits = [any(name.startswith(stem) for name in names) for stem in stems]
        if hits and all(hits):
            exact.add(key)
        elif any(hits):
            loose.add(key)
    return exact or loose


def resolve_ingredients(text: str) -> tuple[set[str], set[str]]:
    """Return (ingredient ids, questionnaire restrictions) that a phrase refers to."""
    ids: set[str] = set()
    flags: set[str] = set()
    for part in _split(text):
        words = _words(part)
        family: set[str] = set()
        for stems, members, flag in FAMILIES:
            if any(_starts(word, stem) for word in words for stem in stems):
                family |= members
                if flag:
                    flags.add(flag)
        if not family and any(w.startswith("кислот") for w in words) and all(w in GENERIC for w in words):
            family = {"salicylic_acid", "aha_glycolic", "lactic_acid", "azelaic_acid", "pha", "citric_acid"}
        ids |= family | _match_labels(words)
    return ids, flags


def disliked_notes(text: str) -> set[str]:
    words = _words(text)
    return {note for stem, note in SCENT_NOTES.items() if any(w.startswith(stem) for w in words)}


def allergy_terms(text: str) -> list[str]:
    """Word stems to look for in product names when a user names an allergen."""
    return [_stem(word) for word in _words(text) if word not in GENERIC and len(word) > 3]


def product_hit(product: Product, entry: dict[str, Any]) -> bool:
    """Whether an allergy or a dislike rules this product out."""
    if entry["kind"] == "like":
        return False
    ids, flags = resolve_ingredients(entry["text"])
    if flags and product.domain == "fragrance":
        flags = flags - {"fragrance_sensitive"} if entry["kind"] == "dislike" else flags
    if ids & set(product.key_ingredients) or flags & set(product.avoid_for):
        return True
    if entry["kind"] != "allergy":
        return product.domain == "fragrance" and bool(disliked_notes(entry["text"]) & set(product.fragrance_families))
    names = _words(f"{product.name} {product.variant_label}")
    return any(name.startswith(term) for term in allergy_terms(entry["text"]) for name in names)


def blocked_ids(catalog: ProductCatalog, entries: Iterable[dict[str, Any]]) -> set[str]:
    entries = [e for e in entries if e["kind"] != "like"]
    return {p.id for p in catalog.products if any(product_hit(p, e) for e in entries)}


def liked_text(entries: Iterable[dict[str, Any]]) -> str:
    return ". ".join(e["text"] for e in entries if e["kind"] == "like")


def describe(catalog: ProductCatalog, entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Add what each entry really changes, so the interface never promises more than that."""
    result = []
    for entry in entries:
        hits = sorted(blocked_ids(catalog, [entry]))
        ids, _ = resolve_ingredients(entry["text"])
        result.append({
            **entry,
            "product_ids": hits,
            "recognized": [humanize_ingredient(i) for i in sorted(ids)] if entry["kind"] != "like" else [],
        })
    return result


def own_item_hits(item: dict[str, Any], entries: Iterable[dict[str, Any]], product: Product | None) -> list[str]:
    """Allergy entries that a product on the user's own shelf runs into."""
    found = []
    for entry in entries:
        if entry["kind"] != "allergy":
            continue
        if product:
            hit = product_hit(product, entry)
        else:
            ids, _ = resolve_ingredients(entry["text"])
            names = _words(item["name"])
            hit = bool(ids & set(item.get("key_ingredients") or [])) or any(
                name.startswith(term) for term in allergy_terms(entry["text"]) for name in names)
        if hit:
            found.append(entry["text"])
    return found


# --- Phrases in the chat ---

_ALLERGY = re.compile(r"(?:аллерги\w*(?:\s+реакци\w*)?(?:\s+есть)?\s+(?:на|к)|не\s*перено\w+|непереносимость)\s+([^.!?;\n]+)", re.I)
_LIKES = re.compile(r"(?<![а-яё])(?:я\s+)?(не\s+люблю|люблю|предпочитаю)\s+([^.!?;\n]+)", re.I)
_NOTE = re.compile(r"(?<![а-яё])запомни(?:те)?[,:]?\s+(?:что\s+)?([^.!?\n]+)", re.I)
_TAIL = re.compile(r"\s*(?:,|\s)\s*(?:поэтому|подбери\w*|собери\w*|посоветуй\w*|составь\w*|сделай\w*|можно|что|но|а|и\s+(?:хочу|нужен|нужна|нужно|подбери\w*|собери\w*))(?![а-яё]).*$", re.I)


def extract_from_message(text: str) -> tuple[list[dict[str, str]], str]:
    """Find things to remember. Returns entries and the rest of the message."""
    entries: list[dict[str, str]] = []
    rest = text

    def take(match: re.Match, kind: str, phrase: str, split: bool) -> None:
        nonlocal rest
        original = phrase
        phrase = re.split(r",\s*(?=бюджет|лимит|подбери|добавь|у меня|меня зовут)", phrase, flags=re.I)[0]
        kept = _TAIL.sub("", phrase).strip(" ,.")
        parts = re.split(r"\s*,\s*|\s+и\s+|\s+или\s+", kept) if split else [kept]
        for part in parts:
            part = " ".join(part.split())[:80]
            if len(part) > 2 and not any(e["text"].lower() == part.lower() for e in entries):
                entries.append({"kind": kind, "text": part})
        rest = rest.replace(match.group(0), original[len(_TAIL.sub("", phrase)):], 1)

    for match in _ALLERGY.finditer(text):
        before = text[: match.start()].lower()
        # "Нет аллергии", "бывает ли аллергия", "если аллергия" are not statements about the user.
        if not re.search(r"(?:нет|без|не\s+бывает|если|ли|от)\s*(?:никакой\s*|есть\s*|у\s+\S+\s*)?$", before):
            take(match, "allergy", match.group(1), split=True)
    for match in _LIKES.finditer(rest):
        if rest[match.end():].lstrip().startswith("?"):
            continue
        dislike = match.group(1).lower().startswith("не")
        take(match, "dislike" if dislike else "like", match.group(2), split=dislike)
    if not entries:
        for match in _NOTE.finditer(rest):
            take(match, "like", match.group(1), split=False)
    return entries[:5], rest.strip(" ,.")
