"""Product catalog loader, slot metadata, and owned-product resolver."""

from __future__ import annotations

import json
import re
from functools import lru_cache
from typing import Optional

from app.config import DATA_DIR
from app.models import OwnedProductInput, Product, ResolvedOwnedProduct


SLOT_METADATA: dict[str, dict] = {
    "cleanser": {"label": "Cleanser", "domain": "skincare", "is_core": True, "order": 1},
    "toner_exfoliant": {"label": "Toner / Exfoliant", "domain": "skincare", "is_core": False, "order": 2},
    "serum_treatment": {"label": "Treatment Serum", "domain": "skincare", "is_core": False, "order": 3},
    "moisturizer": {"label": "Moisturizer", "domain": "skincare", "is_core": True, "order": 4},
    "sunscreen": {"label": "Sunscreen (SPF)", "domain": "skincare", "is_core": True, "order": 5},
    "shampoo": {"label": "Shampoo", "domain": "haircare", "is_core": True, "order": 6},
    "conditioner": {"label": "Conditioner", "domain": "haircare", "is_core": True, "order": 7},
    "hair_treatment": {"label": "Hair / Scalp Treatment", "domain": "haircare", "is_core": False, "order": 8},
}

SKINCARE_SLOTS = ["cleanser", "toner_exfoliant", "serum_treatment", "moisturizer", "sunscreen"]
HAIRCARE_SLOTS = ["shampoo", "conditioner", "hair_treatment"]

INGREDIENT_KEYWORDS: dict[str, list[str]] = {
    "retinol": ["retinol", "retinoid", "tretinoin", "adapalene", "differin", "retinal"],
    "aha_glycolic": ["glycolic", "lactic", "mandelic", "aha"],
    "salicylic_acid": ["salicylic", "bha", "sa cleanser", "sa smoothing"],
    "benzoyl_peroxide": ["benzoyl", "panoxyl", "bpo"],
    "vitamin_c": ["vitamin c", "vit c", "ascorbic", "l-ascorbic", "c+e", "ferulic"],
    "niacinamide": ["niacinamide", "vitamin b3", "b3"],
    "hyaluronic_acid": ["hyaluronic", "hyalu", "ha ", "ha+"],
    "ceramides": ["ceramide", "cerave", "illiyoon", "ato"],
    "azelaic_acid": ["azelaic"],
    "centella_asiatica": ["centella", "cica", "madecassoside", "heartleaf"],
    "panthenol": ["panthenol", "vitamin b5", "b5"],
    "peptides": ["peptide", "buffet", "matrixyl", "k18"],
    "tranexamic_acid": ["tranexamic", "discoloration"],
    "uv_filters": ["spf", "sunscreen", "sun cream", "sun fluid", "sun serum", "uv "],
    "ketoconazole": ["ketoconazole", "nizoral"],
    "zinc_pyrithione": ["zinc pyrithione", "head & shoulders", "anti-dandruff"],
    "sulfates": ["sulfate", "sls", "sles", "clarifying"],
    "sulfate_free": ["sulfate-free", "sulfate free", "everpure", "sheamoisture"],
    "bond_repair": ["olaplex", "bond repair", "bond maintenance", "k18", "citric acid"],
    "keratin": ["keratin", "protein", "collagen"],
    "argan_oil": ["argan", "moroccan"],
    "rosemary_oil": ["rosemary"],
    "shea_butter": ["shea butter", "shea"],
}

CATEGORY_KEYWORDS: list[tuple[str, str, list[str]]] = [
    ("sunscreen", "skincare", ["spf", "sunscreen", "sun cream", "sun fluid", "sun serum", "anthelios", "relief sun"]),
    ("cleanser", "skincare", ["cleanser", "face wash", "facial wash", "cleansing", "gel moussant", "micellar"]),
    ("toner_exfoliant", "skincare", ["toner", "exfoliant", "exfoliating", "toning", "essence", "mist", "lotion toner"]),
    ("moisturizer", "skincare", ["moisturizer", "moisturiser", "cream", "balm", "baume", "gel cream", "water gel", "moisturizing lotion"]),
    ("serum_treatment", "skincare", ["serum", "ampoule", "retinol", "suspension", "treatment", "acid", "drops", "niacinamide", "vitamin c"]),
    ("shampoo", "haircare", ["shampoo", "nizoral"]),
    ("conditioner", "haircare", ["conditioner", "conditioning rinse"]),
    ("hair_treatment", "haircare", ["hair mask", "mask", "leave-in", "scalp serum", "hair oil", "scalp oil", "scalp scrub", "hair density", "k18", "curl cream"]),
]

DEFAULT_SLOT_VALUE_USD: dict[str, float] = {
    "cleanser": 13.0,
    "toner_exfoliant": 14.0,
    "serum_treatment": 16.0,
    "moisturizer": 16.0,
    "sunscreen": 16.0,
    "shampoo": 12.0,
    "conditioner": 11.0,
    "hair_treatment": 14.0,
}


class ProductCatalog:
    """In-memory repository for skincare & haircare products and ingredient rules."""

    def __init__(self, products: list[Product], rules: dict):
        self.products: list[Product] = products
        self.by_id: dict[str, Product] = {p.id: p for p in products}
        self.rules: dict = rules

    def get(self, product_id: str) -> Optional[Product]:
        return self.by_id.get(product_id)

    def filter_products(
        self,
        domain: Optional[str] = None,
        category: Optional[str] = None,
        max_price: Optional[float] = None,
        avoidances: Optional[list[str]] = None,
        query: Optional[str] = None,
    ) -> list[Product]:
        avoid_set = set(avoidances or [])
        avoid_ing_map = self.rules.get("avoidance_ingredient_map", {})
        forbidden_ingredients: set[str] = set()
        for flag in avoid_set:
            forbidden_ingredients.update(avoid_ing_map.get(flag, []))

        q = (query or "").strip().lower()
        results: list[Product] = []
        for p in self.products:
            if domain and p.domain != domain:
                continue
            if category and p.category != category:
                continue
            if max_price is not None and p.price_usd > max_price:
                continue
            if avoid_set and (avoid_set.intersection(p.avoid_for) or forbidden_ingredients.intersection(p.key_ingredients)):
                continue
            if q:
                haystack = f"{p.brand} {p.name} {p.category} {' '.join(p.key_ingredients)} {' '.join(p.target_goals)} {p.description}".lower()
                if q not in haystack:
                    continue
            results.append(p)
        return results

    def _fuzzy_match_catalog(self, custom_name: str) -> Optional[Product]:
        """Match a free-text product name to an existing catalog product if strongly similar."""
        tokens = set(re.findall(r"[a-z0-9]+", custom_name.lower()))
        if len(tokens) < 2:
            return None

        best_product: Optional[Product] = None
        best_score = 0.0
        for p in self.products:
            p_tokens = set(re.findall(r"[a-z0-9]+", f"{p.brand} {p.name}".lower()))
            overlap = len(tokens.intersection(p_tokens))
            if overlap == 0:
                continue
            # Require high precision on the user's input tokens and decent recall on product tokens
            precision = overlap / len(tokens)
            recall = overlap / len(p_tokens)
            f1 = 2 * precision * recall / (precision + recall)
            if f1 > best_score:
                best_score = f1
                best_product = p

        if best_product and best_score >= 0.68:
            return best_product
        return None

    @staticmethod
    def _infer_ingredients(text: str) -> list[str]:
        lower = f" {text.lower()} "
        found: list[str] = []
        for ingredient, patterns in INGREDIENT_KEYWORDS.items():
            if any(pat in lower for pat in patterns):
                found.append(ingredient)
        # Disambiguate sulfate_free vs sulfates
        if "sulfate_free" in found and "sulfates" in found:
            found.remove("sulfates")
        return found

    @staticmethod
    def _infer_slot_and_domain(
        text: str,
        explicit_category: Optional[str] = None,
        explicit_domain: Optional[str] = None,
    ) -> tuple[str, str]:
        if explicit_category and explicit_category in SLOT_METADATA:
            meta = SLOT_METADATA[explicit_category]
            return explicit_category, explicit_domain or meta["domain"]

        lower = text.lower()
        for category, domain, patterns in CATEGORY_KEYWORDS:
            if any(pat in lower for pat in patterns):
                return category, explicit_domain or domain

        if explicit_domain == "haircare":
            return "hair_treatment", "haircare"
        return "serum_treatment", explicit_domain or "skincare"

    @staticmethod
    def _infer_usage_time(category: str, ingredients: list[str]) -> str:
        if category == "sunscreen":
            return "AM"
        if "retinol" in ingredients or "aha_glycolic" in ingredients:
            return "PM"
        if "vitamin_c" in ingredients:
            return "AM"
        if category in ("shampoo", "conditioner"):
            return "2-3x/week"
        if category == "hair_treatment":
            return "1-2x/week"
        return "AM/PM"

    def resolve_owned_products(self, owned_inputs: list[OwnedProductInput]) -> list[ResolvedOwnedProduct]:
        resolved: list[ResolvedOwnedProduct] = []
        for idx, item in enumerate(owned_inputs, start=1):
            # 1. Exact catalog ID match
            if item.product_id and item.product_id in self.by_id:
                p = self.by_id[item.product_id]
                resolved.append(
                    ResolvedOwnedProduct(
                        source="catalog",
                        product_id=p.id,
                        name=p.name,
                        brand=p.brand,
                        domain=p.domain,
                        category=p.category,
                        estimated_value_usd=p.price_usd,
                        usage_time=p.usage_time,
                        key_ingredients=list(p.key_ingredients),
                        avoid_for=list(p.avoid_for),
                        notes="Matched directly from product catalog ($0 new spend).",
                    )
                )
                continue

            # 2. Custom product name: try fuzzy catalog match first
            raw_name = (item.custom_name or item.product_id or f"Owned Product {idx}").strip()
            matched = self._fuzzy_match_catalog(raw_name)
            if matched and (not item.category or item.category == matched.category):
                resolved.append(
                    ResolvedOwnedProduct(
                        source="catalog",
                        product_id=matched.id,
                        name=matched.name,
                        brand=matched.brand,
                        domain=matched.domain,
                        category=matched.category,
                        estimated_value_usd=matched.price_usd,
                        usage_time=matched.usage_time,
                        key_ingredients=list(matched.key_ingredients),
                        avoid_for=list(matched.avoid_for),
                        notes=f"Matched custom entry '{raw_name}' to catalog item '{matched.name}'.",
                    )
                )
                continue

            # 3. Custom unmatched product: infer slot + active ingredients for conflict checks
            category, domain = self._infer_slot_and_domain(raw_name, item.category, item.domain)
            inferred_ingredients = self._infer_ingredients(raw_name)
            combined_ingredients = list(dict.fromkeys([*item.key_ingredients, *inferred_ingredients]))
            usage_time = self._infer_usage_time(category, combined_ingredients)

            resolved.append(
                ResolvedOwnedProduct(
                    source="custom",
                    product_id=f"owned-custom-{idx}",
                    name=raw_name,
                    brand="Owned (Custom)",
                    domain=domain,  # type: ignore[arg-type]
                    category=category,
                    estimated_value_usd=DEFAULT_SLOT_VALUE_USD.get(category, 14.0),
                    usage_time=usage_time,
                    key_ingredients=combined_ingredients,
                    avoid_for=[],
                    notes=(
                        f"Parsed custom owned item as {SLOT_METADATA[category]['label']}"
                        + (f" with detected actives: {', '.join(combined_ingredients)}." if combined_ingredients else ".")
                    ),
                )
            )
        return resolved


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
