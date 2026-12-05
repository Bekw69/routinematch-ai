"""Hybrid Semantic RAG Retriever over the skincare & haircare product catalog."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

from app.catalog import ProductCatalog
from app.models import Product, ResolvedOwnedProduct, UserProfile


# Domain-grounded symptom/phrase expansion for free-text user concerns
CONCERN_EXPANSION_MAP: dict[str, list[str]] = {
    "redness": ["soothing", "centella_asiatica", "panthenol", "azelaic_acid", "sensitive", "barrier_repair"],
    "flaky": ["hydration", "barrier_repair", "ceramides", "dry", "dandruff_control", "ketoconazole"],
    "flakes": ["dandruff_control", "ketoconazole", "zinc_pyrithione", "scalp_health", "hydration"],
    "itchy": ["soothing", "dandruff_control", "scalp_health", "ketoconazole", "centella_asiatica"],
    "acne": ["acne_control", "salicylic_acid", "benzoyl_peroxide", "niacinamide", "acne_prone"],
    "pimple": ["acne_control", "salicylic_acid", "benzoyl_peroxide", "niacinamide"],
    "breakout": ["acne_control", "salicylic_acid", "niacinamide", "oil_control", "acne_prone"],
    "blackhead": ["pore_refining", "salicylic_acid", "niacinamide", "oily"],
    "pore": ["pore_refining", "niacinamide", "salicylic_acid", "oil_control"],
    "shiny": ["oil_control", "oily", "matte", "niacinamide", "l_carnitine"],
    "greasy": ["oil_control", "oily", "oily_scalp", "clarifying", "salicylic_acid"],
    "dark spot": ["brightening", "vitamin_c", "tranexamic_acid", "azelaic_acid", "niacinamide"],
    "hyperpigmentation": ["brightening", "tranexamic_acid", "vitamin_c", "azelaic_acid", "arbutin"],
    "dull": ["brightening", "vitamin_c", "aha_glycolic", "niacinamide"],
    "wrinkle": ["anti_aging", "retinol", "peptides", "vitamin_c", "uv_filters"],
    "fine line": ["anti_aging", "retinol", "peptides", "hyaluronic_acid"],
    "aging": ["anti_aging", "retinol", "peptides", "uv_filters"],
    "tight": ["hydration", "hyaluronic_acid", "ceramides", "dry", "barrier_repair"],
    "stinging": ["soothing", "barrier_repair", "ceramides", "panthenol", "sensitive"],
    "bleached": ["damage_repair", "bond_repair", "keratin", "damaged", "color_treated"],
    "snapping": ["damage_repair", "bond_repair", "keratin", "damaged"],
    "split end": ["damage_repair", "bond_repair", "argan_oil", "damaged"],
    "frizzy": ["frizz_control", "argan_oil", "shea_butter", "curly", "hydration"],
    "frizz": ["frizz_control", "argan_oil", "shea_butter", "hydration"],
    "curl": ["curl_definition", "curly", "shea_butter", "sulfate_free", "frizz_control"],
    "dandruff": ["dandruff_control", "ketoconazole", "zinc_pyrithione", "scalp_health"],
    "thinning": ["hair_growth", "peptides", "biotin", "rosemary_oil", "volume"],
    "hair loss": ["hair_growth", "peptides", "biotin", "rosemary_oil", "caffeine"],
    "flat": ["volume", "fine", "panthenol"],
    "dyed": ["color_treated", "sulfate_free", "damage_repair"],
    "color": ["color_treated", "sulfate_free"],
    "pregnant": ["pregnancy_unsafe"],
}


@dataclass
class ScoredCandidate:
    product: Product
    match_score: float
    semantic_score: float
    type_fit_score: float
    goal_fit_score: float
    synergy_bonus: float
    matched_goals: list[str] = field(default_factory=list)
    matched_traits: list[str] = field(default_factory=list)


class HybridRetriever:
    """Combines TF-IDF semantic retrieval with structured dermatological/trichological scoring."""

    def __init__(self, catalog: ProductCatalog):
        self.catalog = catalog
        self._documents = [self._build_document(p) for p in catalog.products]
        self._id_to_index = {p.id: i for i, p in enumerate(catalog.products)}

        self._word_vectorizer = TfidfVectorizer(
            ngram_range=(1, 2),
            stop_words="english",
            sublinear_tf=True,
        )
        self._char_vectorizer = TfidfVectorizer(
            analyzer="char_wb",
            ngram_range=(3, 5),
            sublinear_tf=True,
        )
        self._word_matrix = self._word_vectorizer.fit_transform(self._documents)
        self._char_matrix = self._char_vectorizer.fit_transform(self._documents)

        # Build quick synergy lookup from rules
        self._synergy_pairs: set[tuple[str, str]] = set()
        for syn in catalog.rules.get("synergies", []):
            ings = syn.get("ingredients", [])
            if len(ings) == 2:
                self._synergy_pairs.add((ings[0], ings[1]))
                self._synergy_pairs.add((ings[1], ings[0]))

    @staticmethod
    def _build_document(product: Product) -> str:
        parts = [
            product.brand,
            product.name,
            product.domain,
            product.category.replace("_", " "),
            " ".join(s.replace("_", " ") for s in product.suitable_skin_types),
            " ".join(h.replace("_", " ") for h in product.suitable_hair_types),
            " ".join(g.replace("_", " ") for g in product.target_goals),
            " ".join(i.replace("_", " ") for i in product.key_ingredients),
            product.description,
        ]
        return " ".join(parts)

    @staticmethod
    def _expand_query(profile: UserProfile, extra_query: str = "") -> tuple[str, set[str]]:
        raw_parts: list[str] = []
        expanded_tokens: set[str] = set()

        if profile.skin_type:
            raw_parts.append(profile.skin_type.replace("_", " "))
        if profile.hair_type:
            raw_parts.append(profile.hair_type.replace("_", " "))
        for trait in profile.hair_traits:
            raw_parts.append(trait.replace("_", " "))
        for goal in profile.skincare_goals + profile.haircare_goals:
            raw_parts.append(goal.replace("_", " "))
            expanded_tokens.add(goal)
        if profile.concerns_text:
            raw_parts.append(profile.concerns_text)
        if extra_query:
            raw_parts.append(extra_query)

        combined_lower = " ".join(raw_parts).lower()
        for phrase, concepts in CONCERN_EXPANSION_MAP.items():
            if phrase in combined_lower:
                expanded_tokens.update(concepts)
                raw_parts.extend(c.replace("_", " ") for c in concepts)

        return " ".join(raw_parts), expanded_tokens

    def _compute_semantic_similarities(self, query_text: str) -> np.ndarray:
        if not query_text.strip():
            return np.zeros(len(self.catalog.products), dtype=float)
        word_vec = self._word_vectorizer.transform([query_text])
        char_vec = self._char_vectorizer.transform([query_text])
        word_sim = cosine_similarity(word_vec, self._word_matrix).ravel()
        char_sim = cosine_similarity(char_vec, self._char_matrix).ravel()
        combined = 0.72 * word_sim + 0.28 * char_sim
        max_val = float(combined.max()) if combined.size else 0.0
        if max_val > 1e-6:
            return np.clip(combined / max_val, 0.0, 1.0)
        return combined

    def retrieve(
        self,
        profile: UserProfile,
        owned_products: Optional[list[ResolvedOwnedProduct]] = None,
        domain: Optional[str] = None,
        category: Optional[str] = None,
        max_price: Optional[float] = None,
        extra_query: str = "",
        top_k: int = 10,
    ) -> list[ScoredCandidate]:
        """Rank eligible products for a profile using Hybrid Semantic RAG + structured scoring."""
        owned = owned_products or []
        owned_ingredients: set[str] = set()
        for item in owned:
            owned_ingredients.update(item.key_ingredients)

        # Infer implicit avoidances from concerns text (e.g., user mentions pregnant / fragrance allergy)
        effective_avoidances = set(profile.avoidances)
        lower_concerns = (profile.concerns_text or "").lower()
        if "pregnan" in lower_concerns:
            effective_avoidances.add("pregnancy_unsafe")
        if "fragrance-free" in lower_concerns or "fragrance free" in lower_concerns or "no fragrance" in lower_concerns:
            effective_avoidances.add("fragrance_sensitive")
        if "sulfate-free" in lower_concerns or "sulfate free" in lower_concerns or "no sulfate" in lower_concerns:
            effective_avoidances.add("sulfate_sensitive")
        if "fungal acne" in lower_concerns:
            effective_avoidances.add("fungal_acne")

        eligible = self.catalog.filter_products(
            domain=domain,
            category=category,
            max_price=max_price,
            avoidances=list(effective_avoidances),
        )
        if not eligible:
            return []

        query_text, expanded_tokens = self._expand_query(profile, extra_query=extra_query)
        sim_vector = self._compute_semantic_similarities(query_text)

        requested_hair_traits = set(profile.hair_traits)
        if profile.hair_type:
            requested_hair_traits.add(profile.hair_type)

        # Also add inferred skin/hair concepts from concerns_text
        inferred_skin_goals = set(profile.skincare_goals).union(
            expanded_tokens.intersection(
                {"acne_control", "hydration", "barrier_repair", "brightening", "anti_aging", "oil_control", "soothing", "pore_refining"}
            )
        )
        inferred_hair_goals = set(profile.haircare_goals).union(
            expanded_tokens.intersection(
                {"dandruff_control", "volume", "frizz_control", "damage_repair", "scalp_health", "hair_growth", "curl_definition", "hydration"}
            )
        )

        scored: list[ScoredCandidate] = []
        for p in eligible:
            idx = self._id_to_index[p.id]
            sem_score = float(sim_vector[idx])

            # 1. Structured Skin / Hair Type Fit (0..1)
            matched_traits: list[str] = []
            if p.domain == "skincare":
                if profile.skin_type and profile.skin_type in p.suitable_skin_types:
                    type_fit = 1.0
                    matched_traits.append(profile.skin_type)
                elif "normal" in p.suitable_skin_types:
                    type_fit = 0.45
                else:
                    type_fit = 0.15
                # Bonus if sensitive skin and fragrance-free
                if profile.skin_type == "sensitive" and "fragrance_sensitive" not in p.avoid_for:
                    type_fit = min(1.0, type_fit + 0.12)
                # Penalize harsh fragranced products slightly for sensitive skin even if flag wasn't checked
                if profile.skin_type == "sensitive" and "fragrance_sensitive" in p.avoid_for:
                    type_fit = max(0.0, type_fit - 0.45)
                target_goals = inferred_skin_goals
            else:
                if requested_hair_traits:
                    overlap = requested_hair_traits.intersection(p.suitable_hair_types)
                    matched_traits.extend(sorted(overlap))
                    # Reward covering primary hair_type and traits
                    base_fit = len(overlap) / max(1, min(len(requested_hair_traits), 3))
                    if profile.hair_type and profile.hair_type in p.suitable_hair_types:
                        base_fit = max(base_fit, 0.72)
                    type_fit = min(1.0, base_fit)
                else:
                    type_fit = 0.6
                # Prefer sulfate-free for color-treated, curly, coily, or dry_scalp hair
                if requested_hair_traits.intersection({"color_treated", "curly", "coily", "dry_scalp", "damaged"}):
                    if "sulfates" in p.key_ingredients:
                        type_fit = max(0.0, type_fit - 0.5)
                    elif "sulfate_free" in p.key_ingredients:
                        type_fit = min(1.0, type_fit + 0.12)
                target_goals = inferred_hair_goals

            # 2. Target Goal Alignment (0..1)
            matched_goals = sorted(target_goals.intersection(p.target_goals))
            if target_goals:
                # Recall over requested goals + precision over product goals
                recall = len(matched_goals) / len(target_goals)
                precision = len(matched_goals) / max(1, len(p.target_goals))
                goal_fit = min(1.0, 0.72 * recall + 0.28 * precision + (0.15 if matched_goals else 0.0))
            else:
                goal_fit = 0.55

            # Ingredient boost when concerns explicitly expand to a key ingredient
            ing_overlap = expanded_tokens.intersection(p.key_ingredients)
            if ing_overlap:
                goal_fit = min(1.0, goal_fit + 0.12 * min(len(ing_overlap), 2))

            # 3. Synergy bonus with already-owned products (0..1)
            synergy_hits = 0
            for owned_ing in owned_ingredients:
                for prod_ing in p.key_ingredients:
                    if (owned_ing, prod_ing) in self._synergy_pairs:
                        synergy_hits += 1
            synergy_bonus = min(1.0, 0.45 * synergy_hits)

            # 4. Quality & value prior (0..1)
            rating_norm = np.clip((p.rating - 4.0) / 1.0, 0.0, 1.0)

            # Weighted composite score on 0..100 scale
            composite = 100.0 * (
                0.28 * sem_score
                + 0.30 * type_fit
                + 0.27 * goal_fit
                + 0.08 * synergy_bonus
                + 0.07 * float(rating_norm)
            )
            scored.append(
                ScoredCandidate(
                    product=p,
                    match_score=round(float(np.clip(composite, 0.0, 100.0)), 1),
                    semantic_score=round(sem_score, 3),
                    type_fit_score=round(type_fit, 3),
                    goal_fit_score=round(goal_fit, 3),
                    synergy_bonus=round(synergy_bonus, 3),
                    matched_goals=matched_goals,
                    matched_traits=matched_traits,
                )
            )

        scored.sort(key=lambda c: (-c.match_score, c.product.price_usd, -c.product.rating))
        return scored[:top_k]
