"""Explain an ingredient list from a package in plain words.

Only names found in data/inci.json are explained. Everything else is shown as unknown, never guessed.
"""

from __future__ import annotations

import json
import re
from functools import lru_cache
from typing import Any, Iterable

from app.ai.retriever import humanize_ingredient
from app.config import DATA_DIR
from app.memory import allergy_terms, resolve_ingredients

GROUPS = [
    ("active", "Активные"), ("spf", "Защита от солнца"), ("care", "Увлажняют и смягчают"), ("clean", "Очищают"),
    ("allergen", "Отдушки и возможные аллергены"), ("keep", "Консерванты"), ("base", "Основа и текстура"),
]
# Questionnaire restriction -> marks in the dictionary that contradict it
RESTRICTIONS = {
    "fragrance_sensitive": ("fragrance", "отдушка"),
    "sulfate_sensitive": ("sulfate", "сульфаты"),
    "silicone_free": ("silicone", "силиконы"),
    "alcohol_sensitive": ("alcohol", "спирт"),
    "pregnancy_unsafe": ("pregnancy", "ретиноиды"),
    "fungal_acne": ("heavy", "плотные эфиры"),
}


@lru_cache(maxsize=1)
def _dictionary() -> list[dict[str, Any]]:
    return json.loads((DATA_DIR / "inci.json").read_text(encoding="utf-8"))


def split_list(text: str) -> list[str]:
    body = re.sub(r"^.{0,40}?(?:ingredients|inci|состав)\s*[:：]\s*", "", text.strip(), flags=re.I | re.S)
    body = re.sub(r"\([^)]*\)", "", body)  # (Shea) Butter, (and), (Water)
    # "1,2-Hexanediol" has a comma inside the name
    parts = re.split(r"(?<!\d),|,(?!\d)|[;•·\n]|\.\s", body)
    names = []
    for part in parts:
        name = re.sub(r"\d+([.,]\d+)?\s*%|[*†]", "", part).strip(" .:-\t").lower()
        name = re.sub(r"\s+", " ", name)
        if len(name) > 1 and name not in names:
            names.append(name)
    return names[:120]


def _find(name: str) -> dict[str, Any] | None:
    best, size = None, 0
    for entry in _dictionary():
        for known in entry["n"]:
            # "avena sativa kernel extract" starts with the plant name; "alcohol" must not match "alcohol free"
            hit = name == known if entry.get("exact") else name == known or name.startswith(known + " ") or any(
                part.strip() == known for part in name.split("/"))
            if hit and len(known) > size:
                best, size = entry, len(known)
    return best


def explain(text: str, allergies: Iterable[str] = (), restrictions: Iterable[str] = ()) -> dict[str, Any]:
    names = split_list(text)
    found: list[dict[str, Any]] = []
    unknown: list[str] = []
    ids: list[str] = []
    flags: set[str] = set()
    for position, name in enumerate(names, start=1):
        entry = _find(name)
        if not entry:
            unknown.append(name)
            continue
        flags.update(entry.get("f", []))
        if entry.get("id") and entry["id"] not in ids:
            ids.append(entry["id"])
        title = entry.get("t") or humanize_ingredient(entry["id"])
        same = next((f for f in found if f["title"] == title), None)
        if same:
            same["names"].append(name)
        else:
            found.append({"title": title, "names": [name], "group": entry["g"], "why": entry["w"], "position": position,
                          "id": entry.get("id"), "flags": entry.get("f", [])})

    alerts = []
    for allergy in allergies:
        wanted, wanted_flags = resolve_ingredients(allergy)
        marks = {RESTRICTIONS[f][0] for f in wanted_flags if f in RESTRICTIONS}
        terms = allergy_terms(allergy)
        hits = [f["names"][0] for f in found if f["id"] in wanted or marks & set(f["flags"])]
        hits += [n for n in names if any(word.startswith(t) for t in terms for word in n.split())]
        if hits:
            alerts.append({"level": "danger", "text": f"Есть «{allergy}» из вашего списка аллергий: {', '.join(dict.fromkeys(hits))}."})
    for code in restrictions:
        mark, label = RESTRICTIONS.get(code, (None, ""))
        if mark in flags:
            alerts.append({"level": "warning", "text": f"В составе {label}, а вы просили исключить такие средства."})
    return {
        "total": len(names),
        "recognized": len(names) - len(unknown),
        "groups": [
            {"id": key, "title": title, "items": [f for f in found if f["group"] == key]}
            for key, title in GROUPS if any(f["group"] == key for f in found)
        ],
        "unknown": unknown,
        "ingredient_ids": ids,
        "alerts": alerts,
    }
