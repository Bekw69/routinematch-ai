"""Product catalog loader, 7-domain slot metadata, filtering, and accurate owned-product recognition."""

from __future__ import annotations

import json
import re
from functools import lru_cache
from typing import Optional

from app.config import DATA_DIR
from app.currency import CurrencyCode, format_amount_from_usd
from app.models import (
    DomainType,
    OwnedProductInput,
    OwnedResolutionCandidate,
    OwnedResolutionResult,
    Product,
    ResolvedOwnedProduct,
)


DOMAIN_LABELS_RU: dict[str, str] = {
    "skincare": "Лицо",
    "haircare": "Волосы и кожа головы",
    "bodycare": "Тело",
    "hands_lips": "Руки, губы и ноги",
    "grooming": "Бритьё и депиляция",
    "fragrance": "Парфюмерия",
    "makeup": "Декоративная косметика",
    "oral": "Зубы",
    "nails": "Ногти",
}

SLOT_METADATA: dict[str, dict] = {
    # Skincare (face)
    "makeup_remover": {"label": "Снятие макияжа", "domain": "skincare", "is_core": False, "order": 1},
    "cleanser": {"label": "Очищение лица", "domain": "skincare", "is_core": True, "order": 2},
    "toner_exfoliant": {"label": "Тонер / эксфолиант", "domain": "skincare", "is_core": False, "order": 3},
    "serum_treatment": {"label": "Сыворотка / актив", "domain": "skincare", "is_core": False, "order": 4},
    "moisturizer": {"label": "Увлажняющий крем", "domain": "skincare", "is_core": True, "order": 5},
    "sunscreen": {"label": "Солнцезащита (SPF)", "domain": "skincare", "is_core": True, "order": 6},
    # Hair & scalp
    "shampoo": {"label": "Шампунь", "domain": "haircare", "is_core": True, "order": 7},
    "conditioner": {"label": "Кондиционер", "domain": "haircare", "is_core": True, "order": 8},
    "hair_treatment": {"label": "Маска / уход для волос и кожи головы", "domain": "haircare", "is_core": False, "order": 9},
    "heat_protectant": {"label": "Термозащита", "domain": "haircare", "is_core": False, "order": 10},
    "hair_styling": {"label": "Укладка волос", "domain": "haircare", "is_core": False, "order": 11},
    # Bodycare
    "body_cleanser": {"label": "Очищение тела", "domain": "bodycare", "is_core": True, "order": 12},
    "bath_tools": {"label": "Мочалка / щётка для тела", "domain": "bodycare", "is_core": False, "order": 13},
    "body_moisturizer": {"label": "Увлажнение тела", "domain": "bodycare", "is_core": True, "order": 14},
    "deodorant": {"label": "Дезодорант", "domain": "bodycare", "is_core": False, "order": 15},
    "body_treatment": {"label": "Целевой уход для тела", "domain": "bodycare", "is_core": False, "order": 16},
    # Hands, lips & feet
    "lip_balm": {"label": "Бальзам для губ", "domain": "hands_lips", "is_core": True, "order": 17},
    "hand_cream": {"label": "Крем для рук", "domain": "hands_lips", "is_core": True, "order": 18},
    "foot_care": {"label": "Уход за ногами", "domain": "hands_lips", "is_core": False, "order": 19},
    # Teeth
    "toothbrush": {"label": "Зубная щётка", "domain": "oral", "is_core": True, "order": 19.1},
    "toothpaste": {"label": "Зубная паста", "domain": "oral", "is_core": True, "order": 19.2},
    "dental_floss": {"label": "Зубная нить", "domain": "oral", "is_core": False, "order": 19.3},
    "mouthwash": {"label": "Ополаскиватель", "domain": "oral", "is_core": False, "order": 19.4},
    # Nails
    "nail_care": {"label": "Уход за ногтями", "domain": "nails", "is_core": True, "order": 19.5},
    "nail_polish": {"label": "Лак для ногтей", "domain": "nails", "is_core": False, "order": 19.6},
    "nail_polish_remover": {"label": "Снятие лака", "domain": "nails", "is_core": False, "order": 19.7},
    # Grooming (shaving & beard)
    "razor": {"label": "Станок", "domain": "grooming", "is_core": False, "order": 19.9},
    "shaving_prep": {"label": "Средство для бритья", "domain": "grooming", "is_core": True, "order": 20},
    "aftershave": {"label": "Средство после бритья", "domain": "grooming", "is_core": True, "order": 21},
    "hair_removal": {"label": "Депиляция", "domain": "grooming", "is_core": False, "order": 20.5},
    "beard_care": {"label": "Уход за бородой", "domain": "grooming", "is_core": False, "order": 22},
    # Optional non-care categories
    "fragrance": {"label": "Аромат", "domain": "fragrance", "is_core": True, "order": 23},
    "base_makeup": {"label": "Тон / BB-крем", "domain": "makeup", "is_core": False, "order": 24},
    "brow_lash": {"label": "Тушь / гель для бровей", "domain": "makeup", "is_core": False, "order": 25},
    "lip_makeup": {"label": "Макияж губ", "domain": "makeup", "is_core": False, "order": 26},
}

SKINCARE_SLOTS = ["makeup_remover", "cleanser", "toner_exfoliant", "serum_treatment", "moisturizer", "sunscreen"]
HAIRCARE_SLOTS = ["shampoo", "conditioner", "hair_treatment", "heat_protectant", "hair_styling"]
BODYCARE_SLOTS = ["body_cleanser", "bath_tools", "body_moisturizer", "deodorant", "body_treatment"]
HANDS_LIPS_SLOTS = ["lip_balm", "hand_cream", "foot_care"]
GROOMING_SLOTS = ["razor", "shaving_prep", "aftershave", "hair_removal", "beard_care"]
FRAGRANCE_SLOTS = ["fragrance"]
MAKEUP_SLOTS = ["base_makeup", "brow_lash", "lip_makeup"]
ORAL_SLOTS = ["toothbrush", "toothpaste", "dental_floss", "mouthwash"]
NAILS_SLOTS = ["nail_care", "nail_polish", "nail_polish_remover"]

DOMAIN_SLOTS: dict[str, list[str]] = {
    "skincare": SKINCARE_SLOTS,
    "haircare": HAIRCARE_SLOTS,
    "bodycare": BODYCARE_SLOTS,
    "hands_lips": HANDS_LIPS_SLOTS,
    "grooming": GROOMING_SLOTS,
    "fragrance": FRAGRANCE_SLOTS,
    "makeup": MAKEUP_SLOTS,
    "oral": ORAL_SLOTS,
    "nails": NAILS_SLOTS,
}

# Only unambiguous format words used purely as a *suggestion* during manual confirmation —
# NEVER auto-assigning unknown strings to skincare/serum_treatment.
UNAMBIGUOUS_CATEGORY_HINTS: list[tuple[str, DomainType, list[str]]] = [
    ("toothpaste", "oral", ["toothpaste", "зубная паста"]),
    ("toothbrush", "oral", ["toothbrush", "зубная щетка", "зубная щётка"]),
    ("dental_floss", "oral", ["dental floss", "зубная нить", "флосс"]),
    ("mouthwash", "oral", ["mouthwash", "ополаскиватель для рта", "ополаскиватель для полости рта"]),
    ("nail_polish_remover", "nails", ["nail polish remover", "снятия лака"]),
    ("nail_care", "nails", ["cuticle oil", "nail hardener", "для кутикулы", "укрепитель ногтей", "масло для ногтей"]),
    ("nail_polish", "nails", ["nail polish", "nail colour", "nail color", "лак для ногтей"]),
    ("fragrance", "fragrance", ["eau de parfum", "eau de toilette", "cologne", "parfum", "духи", "парфюм", "туалетная вода", "одеколон", " edp", " edt"]),
    ("aftershave", "grooming", ["after shave", "aftershave", "post shave", "после бритья"]),
    ("hair_removal", "grooming", ["депиляц", "depilat", "hair removal"]),
    ("razor", "grooming", ["станок", "бритва", "razor", "сменные кассеты"]),
    ("shaving_prep", "grooming", ["shaving gel", "shave gel", "shaving cream", "shaving foam", "для бритья", "пена для бритья", "гель для бритья"]),
    ("beard_care", "grooming", ["beard oil", "beard balm", "масло для бороды", "бальзам для бороды", "для бороды"]),
    ("makeup_remover", "skincare", ["micellar", "cleansing balm", "cleansing oil", "makeup remover", "мицелляр", "гидрофильн", "бальзам для снятия макияжа", "снятие макияжа"]),
    ("sunscreen", "skincare", ["sunscreen", "sun cream", "sun fluid", "sun serum", "spf", "солнцезащит"]),
    ("heat_protectant", "haircare", ["heat protect", "heat tamer", "heat slayer", "thermal", "термозащит"]),
    ("hair_styling", "haircare", ["styling gel", "hair spray", "hairspray", "pomade", "hair fiber", "hair wax", "лак для волос", "гель для укладки", "паста для укладки"]),
    ("shampoo", "haircare", ["shampoo", "шампунь"]),
    ("conditioner", "haircare", ["conditioner", "кондиционер для волос", "бальзам для волос"]),
    ("hair_treatment", "haircare", ["hair mask", "маска для волос", "scalp serum", "сыворотка для кожи головы", "hair oil", "масло для волос", "leave-in"]),
    ("deodorant", "bodycare", ["deodorant", "antiperspirant", "anti-perspirant", "дезодорант", "антиперспирант"]),
    ("bath_tools", "bodycare", ["loofah", "bath sponge", "body brush", "silicone scrubber", "bath lily", "мочалка", "губка для душа", "щётка для тела", "щетка для тела", "люфа"]),
    ("body_cleanser", "bodycare", ["body wash", "shower gel", "shower oil", "гель для душа", "масло для душа"]),
    ("body_moisturizer", "bodycare", ["body lotion", "body cream", "body balm", "крем для тела", "лосьон для тела"]),
    ("foot_care", "hands_lips", ["foot cream", "heel balm", "крем для ног", "крем для стоп", "для пяток"]),
    ("lip_balm", "hands_lips", ["lip balm", "lip therapy", "бальзам для губ", "гигиеническая помада"]),
    ("hand_cream", "hands_lips", ["hand cream", "крем для рук"]),
    ("base_makeup", "makeup", ["bb cream", "cc cream", "foundation", "тональн", "бб крем", "консилер", "concealer"]),
    ("brow_lash", "makeup", ["mascara", "eyebrow gel", "brow gel", "тушь", "гель для бровей"]),
    ("lip_makeup", "makeup", ["lipstick", "lip gloss", "lip tint", "помада", "блеск для губ", "тинт для губ"]),
    ("cleanser", "skincare", ["facial cleanser", "face wash", "facial wash", "гель для умывания", "пенка для умывания"]),
    ("toner_exfoliant", "skincare", ["toner", "тонер", "тоник", "exfoliant", "пилинг"]),
    ("moisturizer", "skincare", ["moisturizer", "moisturiser", "увлажняющий крем для лица", "крем для лица"]),
    ("serum_treatment", "skincare", ["facial serum", "face serum", "сыворотка для лица", "ampoule", "ампула"]),
]

# Used ONLY when explicit/verified actives are present in a product name that user explicitly confirmed
EXPLICIT_ACTIVE_KEYWORDS: dict[str, list[str]] = {
    "retinol": ["retinol", "ретинол", "tretinoin", "adapalene", "retinal"],
    "aha_glycolic": ["glycolic", "гликолевая", "lactic acid", "молочная кислота", "aha"],
    "salicylic_acid": ["salicylic", "салициловая", " bha"],
    "benzoyl_peroxide": ["benzoyl peroxide", "бензоилпероксид"],
    "vitamin_c": ["vitamin c", "витамин с", "ascorbic"],
    "niacinamide": ["niacinamide", "ниацинамид"],
    "hyaluronic_acid": ["hyaluronic", "гиалурон"],
    "ceramides": ["ceramide", "церамид", "керамид"],
    "azelaic_acid": ["azelaic", "азелаинов"],
    "ketoconazole": ["ketoconazole", "кетоконазол"],
}

DEFAULT_SLOT_VALUE_USD: dict[str, float] = {
    "makeup_remover": 14.0,
    "cleanser": 13.0,
    "toner_exfoliant": 14.0,
    "serum_treatment": 16.0,
    "moisturizer": 16.0,
    "sunscreen": 16.0,
    "shampoo": 12.0,
    "conditioner": 11.0,
    "hair_treatment": 14.0,
    "heat_protectant": 12.0,
    "hair_styling": 11.0,
    "body_cleanser": 10.0,
    "bath_tools": 6.0,
    "body_moisturizer": 14.0,
    "deodorant": 7.0,
    "body_treatment": 18.0,
    "lip_balm": 6.0,
    "hand_cream": 9.0,
    "foot_care": 12.0,
    "razor": 6.0,
    "hair_removal": 10.0,
    "shaving_prep": 8.0,
    "aftershave": 14.0,
    "beard_care": 14.0,
    "fragrance": 55.0,
    "base_makeup": 15.0,
    "brow_lash": 9.0,
    "lip_makeup": 12.0,
    "toothbrush": 3.0,
    "toothpaste": 4.0,
    "dental_floss": 3.0,
    "mouthwash": 4.0,
    "nail_care": 4.0,
    "nail_polish": 3.0,
    "nail_polish_remover": 2.0,
}

USAGE_TIME_RU: dict[str, str] = {
    "AM/PM": "Утром и вечером",
    "AM": "Утром",
    "PM": "Вечером",
    "PM (2-3x/week)": "Вечером (2–3 раза в неделю)",
    "PM (3x/week)": "Вечером (3 раза в неделю)",
    "PM (daily)": "Вечером (ежедневно)",
    "2x/week": "2 раза в неделю",
    "2-3x/week": "2–3 раза в неделю",
    "3x/week": "3 раза в неделю",
    "3-4x/week": "3–4 раза в неделю",
    "1-2x/week": "1–2 раза в неделю",
    "1-2x/week (pre-wash)": "1–2 раза в неделю до мытья",
    "2x/week (pre-wash)": "2 раза в неделю до мытья",
    "1x/week (leave-in)": "1 раз в неделю (несмываемый уход)",
    "After wash": "После мытья",
    "After wash / daily ends": "После мытья / на кончики",
}


def localize_usage_time(usage_time: str) -> str:
    return USAGE_TIME_RU.get(usage_time, usage_time)


def suits_gender(product: Product, gender: Optional[str]) -> bool:
    """Unisex products suit everyone. Without a choice, or with "other", nothing is hidden."""
    hidden = {"female": "masculine", "male": "feminine"}.get(gender or "")
    return product.gender_focus != hidden


class ProductCatalog:
    """In-memory repository for multi-category products, rules, and safe owned-item recognition."""

    def __init__(self, products: list[Product], rules: dict):
        self.products: list[Product] = products
        self.by_id: dict[str, Product] = {p.id: p for p in products}
        self.rules: dict = rules

    def get(self, product_id: str) -> Optional[Product]:
        return self.by_id.get(product_id)

    def list_brands(self, domain: Optional[str] = None, category: Optional[str] = None) -> list[str]:
        brands = {
            p.brand
            for p in self.products
            if (not domain or p.domain == domain) and (not category or p.category == category)
        }
        return sorted(brands, key=lambda b: b.lower())

    def filter_products(
        self,
        domain: Optional[str] = None,
        category: Optional[str] = None,
        brand: Optional[str] = None,
        min_price: Optional[float] = None,
        max_price: Optional[float] = None,
        avoidances: Optional[list[str]] = None,
        query: Optional[str] = None,
        exclude_ids: Optional[set[str]] = None,
        stores: Optional[set[str]] = None,
        gender: Optional[str] = None,
    ) -> list[Product]:
        avoid_set = set(avoidances or [])
        avoid_ing_map = self.rules.get("avoidance_ingredient_map", {})
        forbidden_ingredients: set[str] = set()
        for flag in avoid_set:
            forbidden_ingredients.update(avoid_ing_map.get(flag, []))

        q = (query or "").strip().lower()
        brand_norm = (brand or "").strip().lower()
        excluded = exclude_ids or set()
        results: list[Product] = []
        for p in self.products:
            if p.id in excluded:
                continue
            if not suits_gender(p, gender):
                continue
            if stores and p.store_name not in stores:
                continue
            if domain and p.domain != domain:
                continue
            if category and p.category != category:
                continue
            if brand_norm and p.brand.lower() != brand_norm:
                continue
            if min_price is not None and p.price_usd < min_price:
                continue
            if max_price is not None and p.price_usd > max_price:
                continue
            # Do not exclude fragrance domain items for fragrance_sensitive ONLY if user explicitly picked fragrance domain
            effective_avoid = avoid_set - {"fragrance_sensitive"} if p.domain == "fragrance" else avoid_set
            if effective_avoid and (
                effective_avoid.intersection(p.avoid_for) or forbidden_ingredients.intersection(p.key_ingredients)
            ):
                continue
            if q:
                haystack = (
                    f"{p.brand} {p.name} {p.variant_label} {p.domain} {p.category} "
                    f"{DOMAIN_LABELS_RU.get(p.domain, '')} {SLOT_METADATA.get(p.category, {}).get('label', '')} "
                    f"{' '.join(p.key_ingredients)} {' '.join(p.target_goals)} "
                    f"{' '.join(p.fragrance_families)} {p.store_name} {p.description}"
                ).lower()
                q_tokens = [tok for tok in re.findall(r"[a-zа-яё0-9]+", q) if len(tok) >= 2]
                if q_tokens and not all(tok in haystack for tok in q_tokens):
                    continue
            results.append(p)
        return results

    @staticmethod
    def _tokenize(text: str) -> set[str]:
        return set(re.findall(r"[a-zа-яё0-9]+", text.lower()))

    GENERIC_FORMAT_TOKENS = {
        "eau", "de", "parfum", "toilette", "cologne", "edp", "edt",
        "cream", "lotion", "gel", "wash", "cleanser", "shampoo", "conditioner",
        "serum", "toner", "balm", "oil", "mask", "spray", "mist", "stick",
        "for", "the", "and", "with", "plus", "body", "face", "facial", "hair",
        "hand", "lip", "lips", "skin", "care", "daily", "gentle", "moisturizing",
        "hydrating", "repair", "treatment", "solution", "liquid", "fluid", "spf",
    }

    def _score_catalog_matches(self, query: str) -> list[tuple[Product, float]]:
        norm_q = query.strip().lower()
        q_tokens = self._tokenize(norm_q)
        if not q_tokens:
            return []
        q_distinctive = q_tokens - self.GENERIC_FORMAT_TOKENS

        scored: list[tuple[Product, float]] = []
        for p in self.products:
            full_name = f"{p.brand} {p.name}".lower()
            name_only = p.name.lower()

            if norm_q == name_only or norm_q == full_name:
                scored.append((p, 1.0))
                continue

            p_tokens = self._tokenize(full_name)
            overlap = len(q_tokens.intersection(p_tokens))
            if overlap == 0:
                continue

            # Require at least one distinctive (non-generic format) word to overlap
            # so "Creed Aventus Eau de Parfum" never falsely matches "Dior Sauvage Eau de Parfum"
            p_distinctive = p_tokens - self.GENERIC_FORMAT_TOKENS
            if q_distinctive and not q_distinctive.intersection(p_distinctive):
                continue

            precision = overlap / len(q_tokens)
            recall = overlap / len(p_tokens)
            f1 = 2.0 * precision * recall / (precision + recall)

            brand_tokens = self._tokenize(p.brand)
            brand_hit = bool(brand_tokens and brand_tokens.issubset(q_tokens))
            if norm_q in name_only or norm_q in full_name:
                f1 = max(f1, 0.52 + 0.38 * recall)
            elif brand_hit and overlap >= 2:
                f1 = max(f1, 0.48 + 0.35 * recall)

            if precision < 0.45:
                f1 *= precision

            if f1 >= 0.40:
                scored.append((p, round(min(0.99, f1), 3)))

        scored.sort(key=lambda pair: (-pair[1], pair[0].name))
        return scored

    @staticmethod
    def _suggest_category_hint(text: str) -> tuple[Optional[DomainType], Optional[str]]:
        """Suggest domain/category ONLY when unambiguous format keywords exist; otherwise (None, None)."""
        padded = f" {text.lower().strip()} "
        for category, domain, patterns in UNAMBIGUOUS_CATEGORY_HINTS:
            if any(pat in padded for pat in patterns):
                return domain, category
        return None, None

    @staticmethod
    def _default_usage_for_slot(category: str, ingredients: list[str]) -> str:
        if category == "makeup_remover":
            return "Вечером перед умыванием"
        if category == "sunscreen":
            return "Утром"
        if "retinol" in ingredients or "aha_glycolic" in ingredients:
            return "Вечером"
        if "vitamin_c" in ingredients:
            return "Утром"
        if category in ("shampoo", "conditioner"):
            return "2–3 раза в неделю"
        if category == "hair_treatment":
            return "1–2 раза в неделю"
        if category == "heat_protectant":
            return "Перед сушкой феном или укладкой"
        if category == "hair_styling":
            return "При укладке"
        if category == "body_cleanser":
            return "Ежедневно в душе"
        if category == "body_moisturizer":
            return "После душа"
        if category == "deodorant":
            return "Утром"
        if category == "foot_care":
            return "Вечером на чистые стопы"
        if category in ("razor", "hair_removal"):
            return "По необходимости"
        if category == "shaving_prep":
            return "Во время бритья"
        if category == "aftershave":
            return "Сразу после бритья"
        if category == "beard_care":
            return "Утром на чистую бороду"
        if category in ("lip_balm", "hand_cream"):
            return "По необходимости"
        if category == "fragrance":
            return "По ситуации"
        if category in ("toothbrush", "toothpaste"):
            return "Утром и вечером"
        if category == "dental_floss":
            return "Вечером"
        if category == "mouthwash":
            return "После чистки зубов"
        if category == "nail_care":
            return "1–2 раза в неделю"
        if category in ("nail_polish", "nail_polish_remover"):
            return "По желанию"
        if category in ("base_makeup", "brow_lash", "lip_makeup"):
            return "По желанию (макияж)"
        return "Утром и вечером"

    def inspect_owned_input(
        self,
        item: OwnedProductInput,
        currency: CurrencyCode = "KZT",
    ) -> OwnedResolutionResult:
        """Safe product recognition:
        - Exact match -> verified catalog item with known ingredients.
        - Ambiguous -> returns ranked candidates for user selection.
        - Unrecognized -> asks user to confirm category manually; NEVER guesses skincare/serum_treatment
          and NEVER invents ingredients.
        """
        # 1. Exact catalog ID
        if item.product_id and item.product_id in self.by_id:
            p = self.by_id[item.product_id]
            resolved = ResolvedOwnedProduct(
                source="catalog",
                product_id=p.id,
                name=p.name,
                brand=p.brand,
                domain=p.domain,
                category=p.category,
                estimated_value_usd=p.price_usd,
                usage_time=localize_usage_time(p.usage_time),
                key_ingredients=list(p.key_ingredients),
                ingredients_known=True,
                compatibility_verified=True,
                avoid_for=list(p.avoid_for),
                notes="Найдено точное совпадение в каталоге.",
                shelf_item_id=item.shelf_item_id,
            )
            return OwnedResolutionResult(
                status="exact_match",
                confidence="high",
                query=p.name,
                matched_product=resolved,
                suggested_domain=p.domain,
                suggested_category=p.category,
                ingredients_known=True,
                compatibility_verified=True,
                message=f"Найдено в каталоге: {p.name} ({DOMAIN_LABELS_RU[p.domain]} · {SLOT_METADATA[p.category]['label']}).",
            )

        raw_name = (item.custom_name or item.product_id or "").strip()

        # 2. Explicitly confirmed manual entry (user selected category themselves)
        if item.confirmed_manual and item.category and item.category in SLOT_METADATA:
            meta = SLOT_METADATA[item.category]
            domain: DomainType = item.domain or meta["domain"]
            explicit_ings = list(dict.fromkeys(item.key_ingredients or []))
            ing_known = bool(item.ingredients_known) if item.ingredients_known is not None else bool(explicit_ings)
            resolved = ResolvedOwnedProduct(
                source="custom",
                product_id=item.shelf_item_id or f"owned-manual-{abs(hash(raw_name)) % 100000}",
                name=raw_name,
                brand="Добавлено вручную",
                domain=domain,
                category=item.category,
                estimated_value_usd=item.price_usd if item.price_usd is not None else 0.0,
                usage_time=item.usage_time or self._default_usage_for_slot(item.category, explicit_ings),
                key_ingredients=explicit_ings,
                ingredients_known=ing_known,
                compatibility_verified=ing_known,
                avoid_for=[],
                notes=(
                    "Добавлено вручную с указанными активами."
                    if ing_known
                    else "Добавлено вручную: состав не указан, проверка совместимости активов не выполнялась."
                ),
                shelf_item_id=item.shelf_item_id,
            )
            return OwnedResolutionResult(
                status="manual_confirmed",
                confidence="medium",
                query=raw_name,
                matched_product=resolved,
                suggested_domain=domain,
                suggested_category=item.category,
                ingredients_known=ing_known,
                compatibility_verified=ing_known,
                message=f"Подтверждено вручную как «{SLOT_METADATA[item.category]['label']}».",
            )

        # 3. Search catalog for exact / ambiguous matches
        matches = self._score_catalog_matches(raw_name)
        if matches:
            top_p, top_score = matches[0]
            second_score = matches[1][1] if len(matches) > 1 else 0.0
            is_clear_exact = (
                top_score >= 0.92
                or (top_score >= 0.76 and (top_score - second_score) >= 0.12)
            )
            if is_clear_exact and (not item.category or item.category == top_p.category):
                resolved = ResolvedOwnedProduct(
                    source="catalog",
                    product_id=top_p.id,
                    name=top_p.name,
                    brand=top_p.brand,
                    domain=top_p.domain,
                    category=top_p.category,
                    estimated_value_usd=top_p.price_usd,
                    usage_time=localize_usage_time(top_p.usage_time),
                    key_ingredients=list(top_p.key_ingredients),
                    ingredients_known=True,
                    compatibility_verified=True,
                    avoid_for=list(top_p.avoid_for),
                    notes=f"Сопоставлено с позицией каталога «{top_p.name}».",
                    shelf_item_id=item.shelf_item_id,
                )
                return OwnedResolutionResult(
                    status="exact_match",
                    confidence="high",
                    query=raw_name,
                    matched_product=resolved,
                    suggested_domain=top_p.domain,
                    suggested_category=top_p.category,
                    ingredients_known=True,
                    compatibility_verified=True,
                    message=f"Точное совпадение в каталоге: {top_p.name} ({DOMAIN_LABELS_RU[top_p.domain]} · {SLOT_METADATA[top_p.category]['label']}).",
                )

            # Ambiguous: return candidates for user to choose
            cand_models = [
                OwnedResolutionCandidate(
                    product_id=p.id,
                    name=p.name,
                    brand=p.brand,
                    domain=p.domain,
                    domain_label=DOMAIN_LABELS_RU[p.domain],
                    category=p.category,
                    category_label=SLOT_METADATA[p.category]["label"],
                    price_usd=p.price_usd,
                    display_price=format_amount_from_usd(p.price_usd, currency),
                    score=sc,
                )
                for p, sc in matches[:5]
            ]
            hint_dom, hint_cat = self._suggest_category_hint(raw_name)
            return OwnedResolutionResult(
                status="ambiguous",
                confidence="medium",
                query=raw_name,
                matched_product=None,
                candidates=cand_models,
                suggested_domain=hint_dom or cand_models[0].domain,
                suggested_category=hint_cat or cand_models[0].category,
                ingredients_known=False,
                compatibility_verified=False,
                message="Найдено несколько похожих средств. Выберите точный вариант из списка или добавьте средство вручную.",
            )

        # 4. No reliable match -> NEVER default to skincare/serum_treatment & NEVER fabricate ingredients
        hint_dom, hint_cat = self._suggest_category_hint(raw_name)
        hint_text = (
            f" Похоже на категорию «{DOMAIN_LABELS_RU[hint_dom]} · {SLOT_METADATA[hint_cat]['label']}», но нужно ваше подтверждение."
            if hint_dom and hint_cat
            else ""
        )
        return OwnedResolutionResult(
            status="needs_confirmation",
            confidence="low",
            query=raw_name,
            matched_product=None,
            candidates=[],
            suggested_domain=hint_dom,
            suggested_category=hint_cat,
            ingredients_known=False,
            compatibility_verified=False,
            message=(
                f"Средство «{raw_name}» не найдено в каталоге.{hint_text} "
                "Подтвердите категорию вручную — состав и совместимость не угадываются по одному названию."
            ),
        )

    def resolve_owned_products(
        self,
        owned_inputs: list[OwnedProductInput],
        currency: CurrencyCode = "KZT",
    ) -> tuple[list[ResolvedOwnedProduct], list[str]]:
        """Resolve owned inputs into verified routine entries.
        Unrecognized items WITHOUT user-confirmed category are NOT auto-inserted into the routine;
        they are returned in `unresolved_messages` so the user is asked to confirm them.
        """
        resolved: list[ResolvedOwnedProduct] = []
        unresolved: list[str] = []

        for item in owned_inputs:
            res = self.inspect_owned_input(item, currency=currency)
            if res.matched_product is not None:
                resolved.append(res.matched_product)
            else:
                # Backward-compatibility for explicit tests/callers that pass category without confirmed_manual flag
                if item.category and item.category in SLOT_METADATA:
                    manual_item = item.model_copy(update={"confirmed_manual": True})
                    manual_res = self.inspect_owned_input(manual_item, currency=currency)
                    if manual_res.matched_product is not None:
                        resolved.append(manual_res.matched_product)
                        continue
                unresolved.append(res.message)

        return resolved, unresolved


@lru_cache(maxsize=1)
def get_catalog() -> ProductCatalog:
    products_path = DATA_DIR / "products.json"
    rules_path = DATA_DIR / "ingredient_rules.json"
    with products_path.open("r", encoding="utf-8") as f:
        raw_products = json.load(f)
    with rules_path.open("r", encoding="utf-8") as f:
        rules = json.load(f)
    products = [Product(**item) for item in raw_products]
    return ProductCatalog(products=products, rules=rules)
