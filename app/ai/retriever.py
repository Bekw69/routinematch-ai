"""Hybrid Semantic RAG Retriever supporting all 7 product domains, soft gender relevance, & RU/EN queries."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

from app.ai.lexicon import message_language, to_russian
from app.catalog import ProductCatalog
from app.models import Product, ResolvedOwnedProduct, UserProfile


CONCERN_EXPANSION_MAP: dict[str, list[str]] = {
    # English symptoms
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
    "pregnant": ["pregnancy_unsafe"],
    # Russian symptoms & preferences
    "покраснен": ["soothing", "centella_asiatica", "panthenol", "azelaic_acid", "sensitive", "barrier_repair"],
    "шелуш": ["hydration", "barrier_repair", "ceramides", "dry", "dandruff_control"],
    "перхот": ["dandruff_control", "ketoconazole", "zinc_pyrithione", "scalp_health"],
    "зуд": ["soothing", "dandruff_control", "scalp_health", "panthenol"],
    "прыщ": ["acne_control", "salicylic_acid", "benzoyl_peroxide", "niacinamide", "acne_prone"],
    "высыпан": ["acne_control", "salicylic_acid", "niacinamide", "acne_prone"],
    "черные точ": ["pore_refining", "salicylic_acid", "niacinamide"],
    "чёрные точ": ["pore_refining", "salicylic_acid", "niacinamide"],
    "жирн": ["oil_control", "oily", "oily_scalp", "niacinamide"],
    "блеск": ["oil_control", "matte", "niacinamide"],
    "пигмент": ["brightening", "tranexamic_acid", "vitamin_c", "azelaic_acid"],
    "морщин": ["anti_aging", "retinol", "peptides", "uv_filters"],
    "сух": ["hydration", "ceramides", "hyaluronic_acid", "dry", "barrier_repair"],
    "стянутост": ["hydration", "ceramides", "panthenol", "dry"],
    "пуш": ["frizz_control", "argan_oil", "shea_butter"],
    "окраш": ["color_treated", "sulfate_free", "damage_repair"],
    "осветл": ["damage_repair", "bond_repair", "damaged", "color_treated"],
    "ломк": ["damage_repair", "bond_repair", "keratin", "damaged"],
    "выпаден": ["hair_growth", "peptides", "biotin", "rosemary_oil"],
    "объем": ["volume", "fine", "panthenol"],
    "объём": ["volume", "fine", "panthenol"],
    "вросш": ["rough_texture", "salicylic_acid", "urea"],
    "гусиная кожа": ["rough_texture", "salicylic_acid", "urea"],
    "трещин": ["barrier_repair", "panthenol", "petrolatum", "hand_hydration", "lip_hydration"],
    "беремен": ["pregnancy_unsafe"],
    "без отдуш": ["fragrance_sensitive"],
    "без сульфат": ["sulfate_sensitive"],
    "свеж": ["fresh", "citrus", "light"],
    "древесн": ["woody"],
    "цветочн": ["floral"],
    "цитрус": ["citrus", "fresh"],
    "офис": ["daily_office", "light"],
    "вечер": ["evening", "strong"],
    "брить": ["shaving_comfort", "aftershave_soothing", "soothing", "chamomile", "aloe_vera"],
    "раздражен": ["aftershave_soothing", "soothing", "panthenol", "bisabolol", "chamomile"],
    "депиляц": ["hair_removal", "aftershave_soothing"],
    "бород": ["beard_softening", "beard_styling", "cedarwood_oil", "jojoba_oil", "avocado_oil"],
    "щетин": ["shaving_comfort", "beard_softening", "soothing"],
    "термозащит": ["heat_protection", "damage_repair", "antioxidants"],
    "фен": ["heat_protection", "hair_styling", "frizz_control"],
    "утюж": ["heat_protection", "damage_repair"],
    "укладк": ["hair_styling", "styling_polymers", "beeswax", "volume"],
    "стайлинг": ["hair_styling", "styling_polymers"],
    "стоп": ["foot_care", "urea", "hydration", "barrier_repair"],
    "пятк": ["foot_care", "urea", "salicylic_acid", "barrier_repair"],
    "ног": ["foot_care", "urea", "hydration"],
    "демакияж": ["makeup_removal", "micelles", "soothing"],
    "снять макияж": ["makeup_removal", "micelles", "jojoba_oil"],
    "снятие макияж": ["makeup_removal", "micelles", "jojoba_oil"],
    "мицелляр": ["makeup_removal", "micelles"],
    "гидрофильн": ["makeup_removal", "jojoba_oil", "squalane"],
    "мочалк": ["bath_accessories", "rough_texture", "silicone_bristles", "nylon_mesh", "natural_loofah"],
    "губк": ["bath_accessories", "recycled_mesh", "natural_loofah"],
    "щетк": ["bath_accessories", "silicone_bristles", "soft_bristles", "rough_texture"],
    "щётк": ["bath_accessories", "silicone_bristles", "soft_bristles", "rough_texture"],
    "люф": ["bath_accessories", "natural_loofah", "rough_texture"],
    "loofah": ["bath_accessories", "natural_loofah", "recycled_mesh"],
}

GOAL_LABELS_RU: dict[str, str] = {
    "caries_protection": "защита от кариеса",
    "enamel_care": "уход за эмалью",
    "whitening": "удаление налёта и белизна",
    "tooth_sensitivity": "чувствительные зубы",
    "fresh_breath": "свежее дыхание",
    "gum_care": "уход за дёснами",
    "nail_strength": "укрепление ногтей",
    "cuticle_care": "уход за кутикулой",
    "nail_color": "цвет ногтей",
    "acne_control": "уход при высыпаниях",
    "hydration": "увлажнение",
    "barrier_repair": "поддержка барьера",
    "brightening": "выравнивание тона",
    "anti_aging": "антивозрастной уход",
    "oil_control": "контроль блеска",
    "soothing": "успокоение кожи",
    "pore_refining": "уход за порами",
    "dandruff_control": "уход при перхоти",
    "scalp_health": "комфорт кожи головы",
    "damage_repair": "восстановление повреждений",
    "frizz_control": "снижение пушистости",
    "volume": "объём волос",
    "hair_growth": "плотность и рост волос",
    "curl_definition": "формирование завитков",
    "odor_control": "защита от запаха",
    "bath_accessories": "мочалки и щётки для душа",
    "rough_texture": "смягчение неровной текстуры тела",
    "body_acne": "высыпания на теле",
    "lip_hydration": "смягчение губ",
    "hand_hydration": "увлажнение рук",
    "even_tone": "ровный тон",
    "natural_look": "естественный вид",
    "dewy_glow": "сияющий финиш",
    "matte_finish": "матовый финиш",
    "defined_eyes": "выразительные ресницы/брови",
    "lip_color": "оттенок для губ",
    "daily_office": "повседневный / офис",
    "evening": "вечерний выход",
    "sport_casual": "спорт / на каждый день",
    "all_season": "всесезонный",
    "fresh": "свежий аромат",
    "woody": "древесный аромат",
    "floral": "цветочный аромат",
    "citrus": "цитрусовый аромат",
    "oriental": "восточный аромат",
    "gourmand": "сладкий / гурманский аромат",
    "clean_musk": "чистый мускус",
    "shaving_comfort": "комфортное бритьё",
    "aftershave_soothing": "успокоение кожи после бритья",
    "hair_removal": "удаление волос",
    "beard_softening": "смягчение бороды и щетины",
    "beard_styling": "форма и аккуратность бороды",
    "heat_protection": "термозащита при сушке/укладке",
    "hair_styling": "фиксация и укладка волос",
    "foot_care": "уход за кожей стоп и пяток",
    "makeup_removal": "снятие макияжа и SPF",
}

TRAIT_LABELS_RU: dict[str, str] = {
    "oily": "жирная кожа",
    "dry": "сухая кожа",
    "combination": "комбинированная кожа",
    "sensitive": "чувствительная кожа",
    "normal": "нормальная кожа",
    "acne_prone": "склонная к высыпаниям кожа",
    "straight": "прямые волосы",
    "wavy": "волнистые волосы",
    "curly": "кудрявые волосы",
    "coily": "очень кудрявые волосы",
    "oily_scalp": "жирная кожа головы",
    "dry_scalp": "сухая кожа головы",
    "fine": "тонкие волосы",
    "thick": "густые/плотные волосы",
    "damaged": "повреждённые волосы",
    "color_treated": "окрашенные волосы",
    "rough_bumpy": "неровная текстура тела",
}

INTENSITY_LABELS_RU: dict[str, str] = {
    "light": "лёгкая интенсивность",
    "moderate": "умеренная интенсивность",
    "strong": "выраженная интенсивность",
}

FINISH_LABELS_RU: dict[str, str] = {
    "natural": "естественный финиш",
    "dewy": "влажный / сияющий финиш",
    "matte": "матовый финиш",
}

COVERAGE_LABELS_RU: dict[str, str] = {
    "sheer": "лёгкое покрытие",
    "medium": "среднее покрытие",
    "buildable": "наслаиваемое покрытие",
}

INGREDIENT_LABELS_RU: dict[str, str] = {
    "ceramides": "церамиды",
    "niacinamide": "ниацинамид",
    "hyaluronic_acid": "гиалуроновая кислота",
    "salicylic_acid": "салициловая кислота (BHA)",
    "aha_glycolic": "гликолевая кислота (AHA)",
    "retinol": "ретинол",
    "vitamin_c": "витамин C",
    "benzoyl_peroxide": "бензоилпероксид",
    "azelaic_acid": "азелаиновая кислота",
    "centella_asiatica": "центелла азиатская",
    "panthenol": "пантенол (B5)",
    "peptides": "пептиды",
    "tranexamic_acid": "транексамовая кислота",
    "uv_filters": "UV-фильтры",
    "zinc_oxide": "оксид цинка",
    "glycerin": "глицерин",
    "sulfates": "сульфаты",
    "squalane": "сквалан",
    "ketoconazole": "кетоконазол",
    "zinc_pyrithione": "пиритион цинка",
    "sulfate_free": "без сульфатов",
    "bond_repair": "восстановление связей волоса",
    "argan_oil": "аргановое масло",
    "shea_butter": "масло ши",
    "rosemary_oil": "масло розмарина",
    "urea": "мочевина",
    "petrolatum": "вазелин (окклюзив)",
    "lactic_acid": "молочная кислота",
    "citric_acid": "лимонная кислота",
    "biotin": "биотин",
    "tea_tree": "масло чайного дерева",
    "aloe_vera": "алоэ вера",
    "rice_extract": "экстракт риса",
    "oat_extract": "экстракт овса",
    "coconut_oil": "кокосовое масло",
    "vitamin_e": "витамин E",
    "caffeine": "кофеин",
    "collagen_protein": "коллагеновый протеин",
    "l_carnitine": "L-карнитин",
    "ferulic_acid": "феруловая кислота",
    "arbutin": "арбутин",
    "licorice_root": "экстракт солодки",
    "zinc_pca": "цинк PCA",
    "amino_acids": "аминокислоты",
    "birch_sap": "берёзовый сок",
    "green_tea": "зелёный чай",
    "pha": "PHA-кислоты",
    "keratin": "кератин",
    "coco_glucoside": "коко-глюкозид",
    "zinc_gluconate": "глюконат цинка",
    "bisabolol": "бисаболол",
    "silicone_bristles": "мягкий гипоаллергенный силикон",
    "recycled_mesh": "мягкая сетка для душа",
    "nylon_mesh": "нейлоновое отшелушивающее полотно",
    "soft_bristles": "мягкая щетина для тела",
    "natural_loofah": "натуральное волокно рами",
    "bergamot": "бергамот",
    "ambroxan": "амброксан",
    "vanilla": "ваниль",
    "sandalwood": "сандал",
    "cedar": "кедр",
    "musk": "мускус",
    "sea_salt": "морская соль",
    "sage": "шалфей",
    "grapefruit": "грейпфрут",
    "peony": "пион",
    "yuzu": "юдзу",
    "jasmine": "жасмин",
    "lavender": "лаванда",
    "praline": "пралине",
    "kaolin": "каолин",
    "ginseng": "женьшень",
    "chamomile": "ромашка",
    "cedarwood_oil": "масло кедра",
    "macadamia_oil": "масло макадамии",
    "avocado_oil": "масло авокадо",
    "jojoba_oil": "масло жожоба",
    "olive_oil": "оливковое масло",
    "beeswax": "пчелиный воск",
    "lanolin": "ланолин",
    "micelles": "мицеллы",
    "cucumber_extract": "экстракт огурца",
    "styling_polymers": "фиксирующие полимеры",
    "antioxidants": "антиоксиданты",
    "biolipids": "биолипиды",
    "carnauba_wax": "карнаубский воск",
    "castor_oil": "касторовое масло",
    "stearic_acid": "стеариновая кислота",
    "bamboo_extract": "экстракт бамбука",
    "aluminum_chlorohydrate": "хлоргидрат алюминия",
    "aluminum_zirconium": "цирконий алюминия",
    "ambrette": "амбретта",
    "lemon": "лимон",
    "mint": "мята",
    "orange_blossom": "флёрдоранж",
    "amber": "амбра",
    "tonka": "бобы тонка",
    "cocoa": "какао",
    "caramel": "карамель",
    "coffee": "кофе",
    "tobacco": "табак",
    "leather": "кожаные ноты",
    "patchouli": "пачули",
    "cinnamon": "корица",
    "cardamom": "кардамон",
    "pepper": "перец",
    "rose": "роза",
    "iris": "ирис",
    "tuberose": "тубероза",
    "gardenia": "гардения",
    "apple": "яблоко",
    "vetiver": "ветивер",
}


def humanize_ingredient(key: str) -> str:
    return INGREDIENT_LABELS_RU.get(key, key.replace("_", " "))


# Types I–II burn fast, V–VI keep marks after spots and irritation.
PHOTOTYPE_REASONS = {
    1: "Фототип I–II: кожа быстро обгорает, нужна защита SPF 50. На солнце обновляйте каждые 2 часа",
    2: "Фототип III–IV: SPF нужен каждый день, особенно летом и в горах",
    3: "Фототип V–VI: после высыпаний и раздражения легко остаются пятна, поэтому SPF нужен каждый день, даже зимой",
}


def _wishes_in_russian(profile: UserProfile) -> str:
    """The wish as written. Kazakh wishes also get the Russian words that the search index and the map above know."""
    text = profile.concerns_text or ""
    return f"{text} {to_russian(text)}" if text and message_language(text) == "kk" else text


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
    match_reasons: list[str] = field(default_factory=list)
    data_limitations: list[str] = field(default_factory=list)


class HybridRetriever:
    """Combines TF-IDF semantic retrieval with domain-specific structured matching."""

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
            " ".join(b.replace("_", " ") for b in product.suitable_body_types),
            " ".join(f.replace("_", " ") for f in product.fragrance_families),
            product.fragrance_intensity or "",
            " ".join(o.replace("_", " ") for o in product.fragrance_occasions),
            product.makeup_finish or "",
            product.makeup_coverage or "",
            " ".join(g.replace("_", " ") for g in product.target_goals),
            " ".join(i.replace("_", " ") for i in product.key_ingredients),
            product.description,
        ]
        return " ".join(parts)

    @staticmethod
    def _expand_query(profile: UserProfile, extra_query: str = "") -> tuple[str, set[str]]:
        raw_parts: list[str] = []
        expanded_tokens: set[str] = set()

        for val in [
            profile.skin_type,
            profile.hair_type,
            profile.body_skin_type,
            profile.fragrance_intensity,
            profile.makeup_finish,
            profile.makeup_coverage,
        ]:
            if val and val != "unknown":
                raw_parts.append(val.replace("_", " "))
                expanded_tokens.add(val)

        all_lists = (
            profile.hair_traits
            + profile.skincare_goals
            + profile.haircare_goals
            + profile.bodycare_goals
            + profile.hands_lips_goals
            + profile.oral_goals
            + profile.nails_goals
            + profile.grooming_goals
            + profile.fragrance_families
            + profile.fragrance_occasions
            + profile.makeup_goals
        )
        for item in all_lists:
            raw_parts.append(item.replace("_", " "))
            expanded_tokens.add(item)

        if profile.concerns_text:
            raw_parts.append(_wishes_in_russian(profile))
        if profile.liked_text:
            raw_parts.append(profile.liked_text)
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
        exclude_ids: Optional[set[str]] = None,
        top_k: int = 10,
    ) -> list[ScoredCandidate]:
        owned = owned_products or []
        owned_ingredients: set[str] = set()
        for item in owned:
            if item.ingredients_known:
                owned_ingredients.update(item.key_ingredients)

        # Infer implicit avoidances from concerns text (English + Russian)
        effective_avoidances = set(profile.avoidances)
        lower_concerns = _wishes_in_russian(profile).lower()
        if "pregnan" in lower_concerns or "беремен" in lower_concerns:
            effective_avoidances.add("pregnancy_unsafe")
        if any(k in lower_concerns for k in ("fragrance-free", "fragrance free", "no fragrance", "без отдуш")):
            effective_avoidances.add("fragrance_sensitive")
        if any(k in lower_concerns for k in ("sulfate-free", "sulfate free", "no sulfate", "без сульфат")):
            effective_avoidances.add("sulfate_sensitive")
        if "fungal acne" in lower_concerns:
            effective_avoidances.add("fungal_acne")

        all_excluded = set(profile.disliked_product_ids) | set(profile.blocked_product_ids) | (exclude_ids or set())

        eligible = self.catalog.filter_products(
            domain=domain,
            category=category,
            max_price=max_price,
            avoidances=list(effective_avoidances),
            exclude_ids=all_excluded,
            stores=profile.store_names,
            gender=profile.gender,
        )
        if not eligible:
            return []

        query_text, expanded_tokens = self._expand_query(profile, extra_query=extra_query)
        sim_vector = self._compute_semantic_similarities(query_text)

        requested_hair_traits = set(profile.hair_traits)
        if profile.hair_type and profile.hair_type != "unknown":
            requested_hair_traits.add(profile.hair_type)

        inferred_skin_goals = set(profile.skincare_goals).union(
            expanded_tokens.intersection(
                {"acne_control", "hydration", "barrier_repair", "brightening", "anti_aging", "oil_control", "soothing", "pore_refining", "makeup_removal"}
            )
        )
        if profile.uses_makeup in ("sometimes", "daily"):
            inferred_skin_goals.add("makeup_removal")

        inferred_hair_goals = set(profile.haircare_goals).union(
            expanded_tokens.intersection(
                {"dandruff_control", "volume", "frizz_control", "damage_repair", "scalp_health", "hair_growth", "curl_definition", "hydration", "heat_protection", "hair_styling"}
            )
        )
        inferred_body_goals = set(profile.bodycare_goals).union(
            expanded_tokens.intersection({"hydration", "barrier_repair", "soothing", "odor_control", "bath_accessories", "rough_texture", "body_acne"})
        )
        inferred_hands_goals = set(profile.hands_lips_goals).union(
            expanded_tokens.intersection({"lip_hydration", "hand_hydration", "foot_care", "barrier_repair"})
        ) or {"lip_hydration", "hand_hydration", "barrier_repair"}
        inferred_grooming_goals = set(profile.grooming_goals).union(
            expanded_tokens.intersection({"shaving_comfort", "aftershave_soothing", "beard_softening", "beard_styling", "soothing"})
        )
        if profile.shaving_habit in ("face", "body", "both"):
            inferred_grooming_goals.update({"shaving_comfort", "aftershave_soothing"})
        if profile.has_beard in ("stubble", "beard"):
            inferred_grooming_goals.add("beard_softening")
        inferred_makeup_goals = set(profile.makeup_goals)

        scored: list[ScoredCandidate] = []
        for p in eligible:
            idx = self._id_to_index[p.id]
            sem_score = float(sim_vector[idx])
            matched_traits: list[str] = []
            reasons: list[str] = []
            limitations: list[str] = []

            if p.category == "sunscreen" and profile.phototype:
                reasons.append(PHOTOTYPE_REASONS[min(3, (profile.phototype + 1) // 2)])
            if p.domain == "skincare":
                skin_type = profile.skin_type if profile.skin_type and profile.skin_type != "unknown" else None
                if skin_type and skin_type in p.suitable_skin_types:
                    type_fit = 1.0
                    matched_traits.append(skin_type)
                    reasons.append(f"Подходит для: {TRAIT_LABELS_RU.get(skin_type, skin_type)}")
                elif "normal" in p.suitable_skin_types:
                    type_fit = 0.55 if skin_type is None else 0.45
                    if skin_type is None:
                        reasons.append("Универсальный базовый вариант (тип кожи не указан)")
                        limitations.append("Тип кожи не указан — выбран мягкий базовый вариант.")
                else:
                    type_fit = 0.15
                if skin_type == "sensitive" and "fragrance_sensitive" not in p.avoid_for:
                    type_fit = min(1.0, type_fit + 0.12)
                if skin_type == "sensitive" and "fragrance_sensitive" in p.avoid_for:
                    type_fit = max(0.0, type_fit - 0.45)
                target_goals = inferred_skin_goals

            elif p.domain == "haircare":
                if requested_hair_traits:
                    overlap = requested_hair_traits.intersection(p.suitable_hair_types)
                    matched_traits.extend(sorted(overlap))
                    base_fit = len(overlap) / max(1, min(len(requested_hair_traits), 3))
                    if profile.hair_type and profile.hair_type in p.suitable_hair_types:
                        base_fit = max(base_fit, 0.72)
                    type_fit = min(1.0, base_fit)
                    if overlap:
                        labels = ", ".join(TRAIT_LABELS_RU.get(t, t) for t in sorted(overlap)[:2])
                        reasons.append(f"Подходит для: {labels}")
                else:
                    type_fit = 0.6
                    limitations.append("Тип волос и кожи головы не указан — выбран универсальный вариант.")
                if requested_hair_traits.intersection({"color_treated", "curly", "coily", "dry_scalp", "damaged"}):
                    if "sulfates" in p.key_ingredients:
                        type_fit = max(0.0, type_fit - 0.5)
                    elif "sulfate_free" in p.key_ingredients:
                        type_fit = min(1.0, type_fit + 0.12)
                        reasons.append("Без жёстких сульфатов")
                target_goals = inferred_hair_goals

            elif p.domain == "bodycare":
                body_type = profile.body_skin_type if profile.body_skin_type and profile.body_skin_type != "unknown" else None
                if body_type and body_type in p.suitable_body_types:
                    type_fit = 1.0
                    matched_traits.append(body_type)
                    reasons.append(f"Кожа тела: {TRAIT_LABELS_RU.get(body_type, body_type)}")
                elif "normal" in p.suitable_body_types:
                    type_fit = 0.6
                else:
                    type_fit = 0.25
                target_goals = inferred_body_goals

            elif p.domain == "hands_lips":
                body_type = profile.body_skin_type if profile.body_skin_type and profile.body_skin_type != "unknown" else None
                type_fit = 0.9 if (not body_type or body_type in p.suitable_body_types) else 0.6
                target_goals = inferred_hands_goals

            elif p.domain in ("oral", "nails"):
                type_fit = 0.8
                target_goals = set(profile.oral_goals if p.domain == "oral" else profile.nails_goals)

            elif p.domain == "grooming":
                skin_type = profile.skin_type if profile.skin_type and profile.skin_type != "unknown" else None
                if skin_type and p.suitable_skin_types:
                    if skin_type in p.suitable_skin_types:
                        type_fit = 1.0
                        matched_traits.append(skin_type)
                        reasons.append(f"Подходит для: {TRAIT_LABELS_RU.get(skin_type, skin_type)}")
                    else:
                        type_fit = 0.55
                else:
                    type_fit = 0.85
                if skin_type == "sensitive" and "fragrance_sensitive" in p.avoid_for:
                    type_fit = max(0.3, type_fit - 0.15)
                target_goals = inferred_grooming_goals

            elif p.domain == "fragrance":
                fam_prefs = set(profile.fragrance_families)
                occ_prefs = set(profile.fragrance_occasions)
                int_pref = profile.fragrance_intensity if profile.fragrance_intensity and profile.fragrance_intensity != "unknown" else None

                fam_hit = fam_prefs.intersection(p.fragrance_families)
                occ_hit = occ_prefs.intersection(p.fragrance_occasions)

                score_parts = []
                if fam_prefs:
                    score_parts.append(1.0 if fam_hit else 0.1)
                    if fam_hit:
                        reasons.append("Семейство: " + ", ".join(GOAL_LABELS_RU.get(f, f) for f in sorted(fam_hit)[:2]))
                else:
                    score_parts.append(0.6)

                if int_pref:
                    if p.fragrance_intensity == int_pref:
                        score_parts.append(1.0)
                        reasons.append(INTENSITY_LABELS_RU.get(int_pref, int_pref).capitalize())
                    elif (int_pref == "light" and p.fragrance_intensity == "strong") or (int_pref == "strong" and p.fragrance_intensity == "light"):
                        score_parts.append(0.05)
                    else:
                        score_parts.append(0.55)
                else:
                    score_parts.append(0.6)
                    if p.fragrance_intensity:
                        reasons.append(INTENSITY_LABELS_RU.get(p.fragrance_intensity, p.fragrance_intensity).capitalize())

                if occ_prefs:
                    score_parts.append(1.0 if occ_hit else 0.2)
                    if occ_hit:
                        reasons.append("Повод: " + ", ".join(GOAL_LABELS_RU.get(o, o) for o in sorted(occ_hit)[:2]))
                else:
                    score_parts.append(0.6)

                type_fit = float(sum(score_parts) / len(score_parts))
                target_goals = fam_prefs.union(occ_prefs)
                if "fragrance_sensitive" in effective_avoidances:
                    limitations.append("Вы отметили чувствительность к отдушкам — парфюм рекомендуется тестировать точечно или наносить на одежду.")
                limitations.append("Восприятие аромата индивидуально — перед покупкой полного флакона стоит протестировать на коже.")

            else:  # makeup
                finish_pref = profile.makeup_finish if profile.makeup_finish and profile.makeup_finish != "unknown" else None
                cov_pref = profile.makeup_coverage if profile.makeup_coverage and profile.makeup_coverage != "unknown" else None
                skin_type = profile.skin_type if profile.skin_type and profile.skin_type != "unknown" else None

                parts = []
                if finish_pref:
                    if p.makeup_finish == finish_pref:
                        parts.append(1.0)
                        reasons.append(FINISH_LABELS_RU.get(finish_pref, finish_pref).capitalize())
                    else:
                        parts.append(0.3)
                else:
                    parts.append(0.65)
                if cov_pref:
                    if p.makeup_coverage == cov_pref:
                        parts.append(1.0)
                        reasons.append(COVERAGE_LABELS_RU.get(cov_pref, cov_pref).capitalize())
                    else:
                        parts.append(0.4)
                else:
                    parts.append(0.65)
                if p.category == "base_makeup" and skin_type and p.suitable_skin_types:
                    parts.append(1.0 if skin_type in p.suitable_skin_types else 0.35)
                type_fit = float(sum(parts) / len(parts))
                target_goals = inferred_makeup_goals

                if p.requires_shade_match:
                    if profile.makeup_shade_note and profile.makeup_shade_note.strip():
                        reasons.append(f"Учтён комментарий по оттенку: «{profile.makeup_shade_note.strip()}»")
                        limitations.append("Финальный номер оттенка лучше сверить вживую или по свотчам.")
                    else:
                        limitations.append("Оттенок не указан — мы не угадываем цвет; перед покупкой подберите оттенок и подтон.")

            # Goal alignment
            matched_goals = sorted(target_goals.intersection(p.target_goals))
            if target_goals:
                recall = len(matched_goals) / len(target_goals)
                precision = len(matched_goals) / max(1, len(p.target_goals))
                goal_fit = min(1.0, 0.72 * recall + 0.28 * precision + (0.15 if matched_goals else 0.0))
                if matched_goals:
                    g_labels = ", ".join(GOAL_LABELS_RU.get(g, g) for g in matched_goals[:2])
                    reasons.append(f"Закрывает цель: {g_labels}")
            else:
                goal_fit = 0.55

            ing_overlap = expanded_tokens.intersection(p.key_ingredients)
            if ing_overlap:
                goal_fit = min(1.0, goal_fit + 0.12 * min(len(ing_overlap), 2))

            synergy_hits = 0
            for owned_ing in owned_ingredients:
                for prod_ing in p.key_ingredients:
                    if (owned_ing, prod_ing) in self._synergy_pairs:
                        synergy_hits += 1
            synergy_bonus = min(1.0, 0.45 * synergy_hits)
            if synergy_hits > 0:
                reasons.append("Хорошо сочетается с активами ваших текущих средств")

            if effective_avoidances and p.domain not in ("fragrance", "oral", "nails"):
                if "fragrance_sensitive" in effective_avoidances:
                    reasons.append("По каталогу без отдушек")

            # Always give one concrete, catalogue-based reason instead of a generic phrase.
            purpose = ", ".join(GOAL_LABELS_RU[g] for g in p.target_goals[:2] if g in GOAL_LABELS_RU)
            if purpose and not matched_goals:
                reasons = reasons[:3] + [f"Для чего: {purpose}"]

            rating_norm = np.clip((p.rating - 4.0) / 1.0, 0.0, 1.0)

            # Products made for the other gender are filtered out above. Among the rest, one made
            # for the chosen gender gets a small preference; unisex products always stay.
            gender_adj = 0.03 if profile.gender not in ("male", "female") and p.gender_focus == "unisex" else 0.0
            if profile.gender in ("male", "female") and p.gender_focus != "unisex":
                desired_focus = "masculine" if profile.gender == "male" else "feminine"
                if p.gender_focus == desired_focus:
                    gender_adj = 0.04 if p.domain in ("fragrance", "grooming", "haircare") else 0.02

            composite = 100.0 * (
                0.26 * sem_score
                + 0.32 * type_fit
                + 0.27 * goal_fit
                + 0.08 * synergy_bonus
                + 0.07 * float(rating_norm)
                + gender_adj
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
                    match_reasons=list(dict.fromkeys(reasons))[:4],
                    data_limitations=list(dict.fromkeys(limitations)),
                )
            )

        scored.sort(key=lambda c: (-c.match_score, c.product.price_usd, -c.product.rating))
        return scored[:top_k]
