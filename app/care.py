"""Daily care: what to use today, when a product runs out, cheaper analogues and spending.

Pure calculations over shelf records, marks and purchases. Nothing here calls a model.
"""

from __future__ import annotations

import math
import re
from collections import defaultdict
from datetime import date, timedelta
from typing import Any, Iterable, Optional

from app.ai.retriever import GOAL_LABELS_RU, humanize_ingredient
from app.catalog import SLOT_METADATA
from app.memory import NOT_INGREDIENTS
from app.models import Product

PERIODS = ("am", "pm", "any")
# The same order as in the plan: teeth, then the face from the thinnest to the thickest texture.
CARE_ORDER = ["dental_floss", "toothbrush", "toothpaste", "mouthwash", "makeup_remover", "cleanser", "toner_exfoliant",
              "serum_treatment", "moisturizer", "sunscreen"]
REPLACE_BY_TIME = {"toothbrush", "bath_tools", "razor"}  # worn out by age, not used up
SOON_DAYS = 21
# Here the active ingredient is the point of the product, so a shared goal is not enough to call it an analogue.
ACTIVE_CATEGORIES = {"serum_treatment", "toner_exfoliant", "body_treatment", "hair_treatment"}
STRONG_ACTIVES = {"retinol", "aha_glycolic", "salicylic_acid", "benzoyl_peroxide", "azelaic_acid", "ketoconazole", "zinc_pyrithione"}


def periods_for(item: dict[str, Any]) -> list[str]:
    category, usage = item["category"], (item.get("usage_time") or "").upper()
    if item["domain"] == "oral":
        return ["am", "pm"] if category in ("toothbrush", "toothpaste") else ["pm"]
    if item["domain"] != "skincare":
        return ["any"]
    if category == "makeup_remover":
        return ["pm"]
    if category == "sunscreen":
        return ["am"]
    am, pm = "УТР" in usage or "AM" in usage, "ВЕЧЕР" in usage or "PM" in usage
    return [p for p, on in (("am", am), ("pm", pm)) if on] or ["am", "pm"]


def weekly_uses(item: dict[str, Any]) -> Optional[float]:
    """'2–3 раза в неделю' -> 2.5; None for daily products."""
    found = re.search(r"(\d)(?:\s*[–-]\s*(\d))?\s*раза?\s+в\s+неделю", item.get("usage_time") or "", re.I)
    if not found:
        return None
    low, high = int(found[1]), int(found[2] or found[1])
    return (low + high) / 2


def active_items(shelf: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    items = [it for it in shelf if it["status"] == "using" and it.get("in_active_routine", True)]
    rank = {slot: i for i, slot in enumerate(CARE_ORDER)}
    return sorted(items, key=lambda it: (rank.get(it["category"], 50), SLOT_METADATA.get(it["category"], {}).get("order", 99), it["name"]))


def required_ids(items: list[dict[str, Any]], period: str) -> list[str]:
    """Products expected every day. A mask used twice a week never breaks a day."""
    return [it["id"] for it in items if period in periods_for(it) and weekly_uses(it) is None]


def period_complete(items: list[dict[str, Any]], period: str, marked: set[str]) -> bool:
    needed = required_ids(items, period)
    return bool(needed) and set(needed) <= marked


def streak(complete_days: set[str], today: date) -> int:
    """Days in a row with at least one finished part. Today does not break it until it is over."""
    day = today if today.isoformat() in complete_days else today - timedelta(days=1)
    count = 0
    while day.isoformat() in complete_days:
        count += 1
        day -= timedelta(days=1)
    return count


def parse_day(value: Optional[str]) -> Optional[date]:
    try:
        return date.fromisoformat((value or "")[:10])
    except ValueError:
        return None


def _add_months(day: date, months: int) -> date:
    index = day.year * 12 + day.month - 1 + months
    year, month = divmod(index, 12)
    last = (date(year + (month == 11), (month + 1) % 12 + 1, 1) - timedelta(days=1)).day
    return date(year, month + 1, min(day.day, last))


def forecast(item: dict[str, Any], marks: list[dict[str, Any]], today: date) -> dict[str, Any]:
    """Estimate when a product ends.

    Days without any mark count as ordinary use. On days when the tracker was used,
    a daily face or teeth product counts only as often as it was marked.
    """
    opened, supply = parse_day(item.get("opened_date")), item.get("estimated_days_supply")
    if not opened:
        return {"missing": "opened_date"}
    expires = _add_months(opened, int(item["pao_months"])) if item.get("pao_months") else None
    if not supply and not expires:
        return {"missing": "supply"}

    days_left: Optional[int] = None
    if supply:
        periods = [p for p in periods_for(item) if p != "any"]
        elapsed = max(0, (today - opened).days)
        used = float(elapsed)
        if periods and weekly_uses(item) is None and item["category"] not in REPLACE_BY_TIME:
            tracked = {m["day"] for m in marks if opened.isoformat() <= m["day"] < today.isoformat()}
            own = sum(1 for m in marks if m["item_id"] == item["id"] and m["day"] in tracked)
            used = elapsed - len(tracked) + own / len(periods)
        days_left = max(0, math.ceil(supply - used))
    ends = today + timedelta(days=days_left) if days_left is not None else None
    reason = "supply"
    if expires and (ends is None or expires < ends):
        ends, reason = expires, "pao"
        days_left = max(0, (expires - today).days)
    total = max(1, (ends - opened).days)
    return {
        "days_left": days_left,
        "ends_on": ends.isoformat(),
        "reason": reason,
        "share_left": round(min(1.0, days_left / total), 3),
        "replace": item["category"] in REPLACE_BY_TIME,
    }


# --- Cheaper analogues ---

def monthly_cost(price_usd: Optional[float], days_supply: Optional[int]) -> Optional[float]:
    if not price_usd or not days_supply:
        return None
    return price_usd * 30.0 / days_supply


def _ingredients(values: Iterable[str]) -> set[str]:
    return set(values) - NOT_INGREDIENTS


def _spf(name: str) -> int:
    found = re.search(r"SPF\s*(\d+)", name, re.I)
    return int(found[1]) if found else 0


def estimated_monthly(items: Iterable[dict[str, Any]]) -> dict[str, Any]:
    """What the products in use cost per 30 days by estimate. Products without a price or supply are counted, not guessed."""
    costs = [monthly_cost(it.get("price_usd"), it.get("estimated_days_supply")) for it in items]
    known = [c for c in costs if c is not None]
    return {"total_usd": round(sum(known), 4), "counted": len(known), "skipped": len(costs) - len(known)}


def best_saving(analogs: Iterable[dict[str, Any]]) -> float:
    """The largest monthly saving among the analogues the user is shown."""
    return max((a["monthly_saving_usd"] for a in analogs), default=0.0)


def rank_analogs(reference: dict[str, Any], candidates: Iterable[Product], limit: int = 4) -> list[dict[str, Any]]:
    """Products of the same type that cost less per month and share ingredients or purpose.

    The most alike come first. The one that saves the most is always in the list, so "up to" can be reached.
    """
    base = monthly_cost(reference.get("price_usd"), reference.get("estimated_days_supply"))
    if base is None:
        return []
    ref_ings = _ingredients(reference.get("key_ingredients") or [])
    ref_goals = set(reference.get("target_goals") or [])
    found = []
    for p in candidates:
        cost = monthly_cost(p.price_usd, p.estimated_days_supply)
        if p.id == reference.get("product_id") or cost is None or cost > base * 0.95:
            continue
        shared = ref_ings & _ingredients(p.key_ingredients)
        goals = ref_goals & set(p.target_goals)
        if (ref_ings or ref_goals) and not shared and (not goals or p.category in ACTIVE_CATEGORIES):
            continue
        # Never bring in a strong active or weaker sun protection just because it is cheaper.
        if (STRONG_ACTIVES & set(p.key_ingredients)) - ref_ings or _spf(f"{p.name} {p.variant_label}") < _spf(reference.get("name") or ""):
            continue
        union = ref_ings | _ingredients(p.key_ingredients)
        goal_union = ref_goals | set(p.target_goals)
        score = 0.65 * (len(shared) / len(union) if union else 0) + 0.35 * (len(goals) / len(goal_union) if goal_union else 0)
        found.append({
            "product": p,
            "similarity": round(score, 3),
            "shared_ingredients": [humanize_ingredient(i) for i in sorted(shared)],
            "shared_goals": [GOAL_LABELS_RU[g] for g in sorted(goals) if g in GOAL_LABELS_RU],
            "monthly_cost_usd": round(cost, 4),
            "monthly_saving_usd": round(base - cost, 4),
        })
    found.sort(key=lambda a: (-round(a["similarity"], 1), -a["monthly_saving_usd"]))
    top = found[:limit]
    if found:
        cheapest = max(found, key=lambda a: a["monthly_saving_usd"])
        if cheapest not in top:
            top[-1] = cheapest
    return top


def purchase_saving(old_item: dict[str, Any], price_usd: float, days_supply: Optional[int]) -> float:
    """What a cheaper replacement saves over its whole supply."""
    old = monthly_cost(old_item.get("price_usd"), old_item.get("estimated_days_supply"))
    new = monthly_cost(price_usd, days_supply)
    if old is None or new is None:
        return 0.0
    return max(0.0, (old - new) * days_supply / 30.0)


# --- Spending ---

def spending(purchases: list[dict[str, Any]], today: date, months: int = 6) -> dict[str, Any]:
    totals: dict[str, float] = defaultdict(float)
    for p in purchases:
        totals[p["purchased_on"][:7]] += p["price_usd"]
    keys = [_add_months(today.replace(day=1), -i).isoformat()[:7] for i in range(months - 1, -1, -1)]
    series = [{"month": key, "total_usd": round(totals.get(key, 0.0), 4)} for key in keys]
    while len(series) > 1 and not series[0]["total_usd"]:
        series.pop(0)
    current = keys[-1]
    return {
        "month": current,
        "month_total_usd": round(totals.get(current, 0.0), 4),
        "months": series,
        "saved_usd": round(sum(p.get("saved_usd") or 0.0 for p in purchases), 4),
        "purchases": purchases[:50],
    }
