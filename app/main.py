"""FastAPI backend server for RoutineMatch AI (persistent workspace, shelf, routine, and assistant)."""

from __future__ import annotations

from collections import OrderedDict
from threading import Lock
from time import monotonic

import json
import re

import httpx
from fastapi.responses import StreamingResponse
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import MutableHeaders
from datetime import date, datetime, timedelta, timezone
from urllib.parse import quote
from typing import Any, Optional

from fastapi import FastAPI, Header, HTTPException, Query, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.ai.agent import RoutineMatchAgent, _build_schedule, _steps_to_refs
from app.ai.assistant import REPLY_LANGUAGE, RoutineAssistant
from app.ai.personal import personal_reply, named, safe_choices
from app.ai.catalog_answers import catalog_reply
from app.ai.compatibility import RoutineItemRef, owned_to_ref, product_to_ref
from app.ai.optimizer import compute_budget_diff
from app.ai.retriever import humanize_ingredient
from app.auth import (
    GENDER_PROFILE_LABELS_RU,
    GENDER_PROFILE_STARTER_DOMAINS,
    GENDER_PROFILE_TO_USER_GENDER,
    extract_bearer_token,
    generate_session_token,
    hash_password,
    hash_session_token,
    normalize_login,
    validate_login,
    validate_password,
    verify_password,
)
from app.catalog import (
    DOMAIN_LABELS_RU,
    SLOT_METADATA,
    ProductCatalog,
    get_catalog,
    localize_usage_time,
    suits_gender,
)
from app.config import FRONTEND_DIR, settings
from app.currency import count_ru
from app.currency import (
    CurrencyCode,
    DEMO_KZT_PER_USD,
    FX_DISCLOSURE_RU,
    currency_to_usd,
    format_amount_from_usd,
    price_source_label,
)
from app.care import (
    SOON_DAYS,
    active_items,
    best_saving,
    estimated_monthly,
    forecast,
    period_complete,
    parse_day,
    periods_for,
    purchase_saving,
    rank_analogs,
    required_ids,
    spending,
    streak,
    weekly_uses,
)
from app.memory import blocked_ids, describe, liked_text, own_item_hits
from app import composition, jira, scan, weather
from app.models import (
    AudienceUpdate,
    CityUpdate,
    CompositionRequest,
    DiaryEntryCreate,
    FeedbackCreate,
    GenderOption,
    PriceNoteCreate,
    ScanRequest,
    CareMarkRequest,
    MemoryCreate,
    PurchaseCreate,
    STORE_NAMES,
    ShareSettings,
    StoreId,
    StoresUpdate,
    PriceTierUpdate,
    PhototypeUpdate,
    AccountProfileModeUpdate,
    ChatApplyRequest,
    ChatRequest,
    LoginRequest,
    PasswordChangeRequest,
    OwnedProductInput,
    OwnedResolutionResult,
    PinStepRequest,
    RebalanceRequest,
    RegisterRequest,
    ReplaceStepRequest,
    RoutineResponse,
    RoutineStep,
    ShelfItemCreate,
    ShelfItemUpdate,
    UserProfile,
    WorkspaceCurrencyUpdate,
    WorkspaceIdentityUpdate,
)
from app.storage import LocalStore, get_store


app = FastAPI(
    title="MySelfCare",
    description="Персональный помощник по уходу и косметике в рамках бюджета.",
    version="0.5.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


class NoStoreForApi:
    """Photos, notes and plans must not stay in the browser cache of a shared computer."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or not scope["path"].startswith("/api/"):
            return await self.app(scope, receive, send)

        async def send_with_header(message):
            if message["type"] == "http.response.start":
                MutableHeaders(scope=message).setdefault("Cache-Control", "no-store")
            await send(message)

        await self.app(scope, receive, send_with_header)


app.add_middleware(NoStoreForApi)


def _get_agent() -> RoutineMatchAgent:
    if not hasattr(app.state, "agent"):
        app.state.agent = RoutineMatchAgent(get_catalog())
    return app.state.agent


def _get_assistant() -> RoutineAssistant:
    if not hasattr(app.state, "assistant"):
        app.state.assistant = RoutineAssistant(get_catalog(), _get_agent())
    return app.state.assistant


def _get_store() -> LocalStore:
    if not hasattr(app.state, "store"):
        app.state.store = get_store()
    return app.state.store


def _workspace_id(x_workspace_id: Optional[str]) -> str:
    raw = (x_workspace_id or "default").strip()
    cleaned = "".join(ch for ch in raw if ch.isalnum() or ch in ("-", "_"))[:48]
    return cleaned or "default"


def _resolve_auth_user(authorization: Optional[str], store: LocalStore) -> Optional[dict[str, Any]]:
    raw_token = extract_bearer_token(authorization)
    if not raw_token:
        return None
    return store.get_user_by_session_hash(hash_session_token(raw_token))


def _resolve_workspace(
    authorization: Optional[str],
    x_workspace_id: Optional[str],
    store: LocalStore, *, stateless: bool = False,
) -> tuple[str, Optional[dict[str, Any]], bool]:
    """Return (workspace_id, auth_user_or_none, should_persist)."""
    user = _resolve_auth_user(authorization, store)
    if user:
        return user["workspace_id"], user, True
    guest_id = _workspace_id(x_workspace_id)
    if authorization is not None or guest_id.startswith("acct-"):
        raise HTTPException(status_code=401, detail="Войдите в аккаунт повторно.")
    if stateless and x_workspace_id is None:
        return "", None, False
    if not x_workspace_id or guest_id == "default" or guest_id != x_workspace_id:
        raise HTTPException(status_code=400, detail="Укажите корректный X-Workspace-Id.")
    return guest_id, None, True


def _shelf_to_owned_inputs(shelf: list[dict[str, Any]]) -> list[OwnedProductInput]:
    return [
        OwnedProductInput(
            product_id=it.get("product_id"),
            custom_name=it["name"],
            domain=it["domain"],
            category=it["category"],
            key_ingredients=it.get("key_ingredients", []),
            ingredients_known=it.get("ingredients_known", False),
            confirmed_manual=True,
            usage_time=it.get("usage_time"),
            price_usd=it.get("price_usd"),
            shelf_item_id=it["id"],
        )
        for it in shelf
        if it["status"] == "using" and it.get("in_active_routine", True)
    ]


def _enrich_profile_with_workspace(
    profile: UserProfile,
    store: LocalStore,
    ws_id: str,
    merge_shelf: bool = True,
) -> UserProfile:
    shelf = store.list_shelf_items(ws_id)
    pins = store.get_pinned_slots(ws_id)

    disliked = set(profile.disliked_product_ids)
    for it in shelf:
        if it["status"] == "disliked" and it.get("product_id"):
            disliked.add(it["product_id"])

    memories = store.list_memories(ws_id)
    merged_pins = {**pins, **profile.pinned_slots}
    merged_owned = list(profile.owned_products)
    if merge_shelf and not merged_owned:
        merged_owned = _shelf_to_owned_inputs(shelf)

    return profile.model_copy(
        update={
            "disliked_product_ids": sorted(disliked),
            "pinned_slots": merged_pins,
            "owned_products": merged_owned,
            "blocked_product_ids": sorted(blocked_ids(get_catalog(), memories)),
            "liked_text": liked_text(memories),
        }
    )


def _build_dynamic_summary_ru(routine: RoutineResponse, currency: CurrencyCode) -> str:
    rec_count = sum(1 for s in routine.steps if s.status == "recommended")
    owned_count = sum(1 for s in routine.steps if s.status == "owned")
    spend_str = format_amount_from_usd(routine.total_new_spend_usd, currency)
    budget_str = format_amount_from_usd(routine.budget_usd, currency)
    rem_str = format_amount_from_usd(routine.remaining_budget_usd, currency)

    if not routine.is_complete_routine and routine.missing_slot_labels:
        lead = (
            f"Подобран неполный набор ({count_ru(len(routine.steps))}: докупить {rec_count}, уже есть {owned_count}) "
            f"на {spend_str} при бюджете {budget_str}. "
            f"Не хватило бюджета на базовые категории: {', '.join(routine.missing_slot_labels)}."
        )
    else:
        lead = (
            f"Текущий набор ({count_ru(len(routine.steps))}: докупить {rec_count}, уже есть {owned_count}) "
            f"на {spend_str} из {budget_str} (остаток {rem_str})."
        )
    parts = [lead]
    if owned_count > 0:
        parts.append(
            f"Средства с вашей полки учтены без повторных трат (ориентировочная экономия {format_amount_from_usd(routine.owned_savings_usd, currency)})."
        )
    if routine.synergies:
        parts.append(f"Удачная связка активов: {routine.synergies[0].title}.")
    return " ".join(parts)


def _reformat_routine_currency(
    routine_dict: dict[str, Any],
    currency: CurrencyCode,
    profile_dict: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """Re-format all monetary strings of a saved routine cleanly when switching currency."""
    routine = RoutineResponse(**routine_dict)
    src_label = price_source_label(currency)
    for s in routine.steps:
        s.display_price = format_amount_from_usd(s.effective_cost_usd, currency)
        if s.status == "recommended":
            s.price_source = src_label
        if s.monthly_cost_usd is not None:
            s.display_monthly_cost = format_amount_from_usd(s.monthly_cost_usd, currency)

    for d in routine.budget_diff:
        delta_fmt = format_amount_from_usd(abs(d.price_delta_usd), currency)
        if abs(d.price_delta_usd) < 0.01:
            d.display_delta = "0"
        elif d.price_delta_usd < 0:
            d.display_delta = f"−{delta_fmt}"
        else:
            d.display_delta = f"+{delta_fmt}"

        if d.action == "downgraded":
            d.reason = f"Заменено на более доступный вариант (экономия {delta_fmt}), чтобы сохранить шаг «{d.slot_label}»."
        elif d.action == "upgraded":
            d.reason = f"Подобран более подходящий вариант (+{delta_fmt}) в рамках обновлённого бюджета."
        elif d.action == "removed":
            step_kind = "базовый шаг" if SLOT_METADATA.get(d.slot, {}).get("is_core") else "дополнительный шаг"
            d.reason = f"Временно убран {step_kind} «{d.slot_label}», чтобы уложиться в бюджет {format_amount_from_usd(routine.budget_usd, currency)}."
        elif d.action == "added":
            d.reason = f"Добавлен шаг «{d.slot_label}» при бюджете {format_amount_from_usd(routine.budget_usd, currency)}."

    routine.currency = currency
    routine.fx_disclosure = FX_DISCLOSURE_RU if currency == "KZT" else "Цены указаны ориентировочно в USD по каталогу прототипа."
    routine.display_budget = format_amount_from_usd(routine.budget_usd, currency)
    routine.display_total_spend = format_amount_from_usd(routine.total_new_spend_usd, currency)
    routine.display_remaining = format_amount_from_usd(routine.remaining_budget_usd, currency)
    routine.display_owned_savings = format_amount_from_usd(routine.owned_savings_usd, currency)
    routine.display_monthly_cost = format_amount_from_usd(routine.estimated_monthly_cost_usd, currency)

    if profile_dict and routine.missing_slots:
        prof = UserProfile(**profile_dict).model_copy(update={"currency": currency})
        routine.budget_solutions = _get_agent()._compute_budget_solutions(prof, routine.missing_slots)
    routine.warnings = [
        (
            f"Неполный набор: бюджета {routine.display_budget} не хватило на базовые категории ({', '.join(routine.missing_slot_labels)})."
            if w.startswith("Неполный набор:")
            else w
        )
        for w in routine.warnings
    ]
    routine.summary = _build_dynamic_summary_ru(routine, currency)
    return routine.model_dump()


def _recalculate_routine_from_steps(
    routine: RoutineResponse,
    profile: UserProfile,
    catalog: ProductCatalog,
    agent: RoutineMatchAgent,
    pinned_slots: dict[str, str],
) -> RoutineResponse:
    currency = profile.currency
    src_label = price_source_label(currency)
    for s in routine.steps:
        s.is_pinned = pinned_slots.get(s.slot) == s.product_id
        s.display_price = format_amount_from_usd(s.effective_cost_usd, currency)
        s.price_source = "уже на вашей полке" if s.status == "owned" else src_label
        if s.monthly_cost_usd is not None:
            s.display_monthly_cost = format_amount_from_usd(s.monthly_cost_usd, currency)

    total_spend = round(sum(s.effective_cost_usd for s in routine.steps), 2)
    remaining = round(max(0.0, profile.budget_usd - total_spend), 2)
    owned_savings = round(sum(s.price_usd for s in routine.steps if s.status == "owned"), 2)
    monthly_total = round(sum((s.monthly_cost_usd or 0.0) for s in routine.steps), 2)

    refs = _steps_to_refs(routine.steps, catalog)
    conflicts, synergies, warnings = agent.compatibility.evaluate_routine(refs)
    if total_spend > profile.budget_usd + 1e-6:
        over = format_amount_from_usd(total_spend - profile.budget_usd, currency)
        warnings.append(
            f"Текущий набор превышает заданный бюджет на {over} (из-за ручной замены). Вы можете пересчитать бюджет или выбрать более доступный вариант."
        )

    routine.total_new_spend_usd = total_spend
    routine.remaining_budget_usd = remaining
    routine.owned_savings_usd = owned_savings
    routine.estimated_monthly_cost_usd = monthly_total
    routine.display_budget = format_amount_from_usd(profile.budget_usd, currency)
    routine.display_total_spend = format_amount_from_usd(total_spend, currency)
    routine.display_remaining = format_amount_from_usd(remaining, currency)
    routine.display_owned_savings = format_amount_from_usd(owned_savings, currency)
    routine.display_monthly_cost = format_amount_from_usd(monthly_total, currency)
    routine.schedule = _build_schedule(routine.steps)
    routine.conflicts = conflicts
    routine.synergies = synergies
    routine.warnings = warnings
    routine.summary = _build_dynamic_summary_ru(routine, currency)
    return routine


def _enrich_shelf_items(items: list[dict[str, Any]], catalog: ProductCatalog) -> list[dict[str, Any]]:
    enriched: list[dict[str, Any]] = []
    for it in items:
        prod = catalog.by_id.get(it.get("product_id") or "")
        enriched.append(
            {
                **it,
                "variant_label": prod.variant_label if prod else "",
                "size_ml": prod.size_ml if prod else None,
                "image_url": prod.image_url if prod else None,
                "image_source": prod.image_source if prod else None,
                "store_name": prod.store_name if prod else "",
                "product_url": prod.product_url if prod else None,
                "link_type": prod.link_type if prod else None,
            }
        )
    return enriched


def _enrich_routine_steps_from_catalog(routine_dict: Optional[dict[str, Any]], catalog: ProductCatalog) -> Optional[dict[str, Any]]:
    """Keep photo/variant/store metadata on saved routine steps synced with the live catalog."""
    if not routine_dict or not isinstance(routine_dict.get("steps"), list):
        return routine_dict
    for st in routine_dict["steps"]:
        pid = st.get("product_id")
        prod = catalog.by_id.get(pid or "")
        if prod:
            st["variant_label"] = prod.variant_label
            st["gender_focus"] = prod.gender_focus
            st["image_url"] = prod.image_url
            st["image_source"] = prod.image_source
            st["store_name"] = prod.store_name
            st["product_url"] = prod.product_url
            st["link_type"] = prod.link_type
            st["size_ml"] = prod.size_ml
    return routine_dict


# --- Health & Metadata ---

@app.get("/api/health")
def health() -> dict:
    catalog = get_catalog()
    llm_cfg = settings.resolve_chat_llm()
    return {
        "status": "ok",
        "catalog_size": len(catalog.products),
        "llm_configured": llm_cfg["configured"],
        "llm_provider": llm_cfg["provider"],
        "ai_mode_config": settings.routinematch_ai_mode,
        "llm_model": llm_cfg["model"] if llm_cfg["configured"] else "local-catalog-optimizer-v2",
        "demo_kzt_per_usd": DEMO_KZT_PER_USD,
        "fx_disclosure": FX_DISCLOSURE_RU,
    }


@app.get("/api/metadata")
def metadata() -> dict:
    catalog = get_catalog()
    return {
        "domains": [
            {"id": "skincare", "label": "Лицо", "hint": "Очищение, снятие макияжа, увлажнение, SPF"},
            {"id": "haircare", "label": "Волосы и кожа головы", "hint": "Шампунь, кондиционер, маски, термозащита, укладка"},
            {"id": "bodycare", "label": "Тело", "hint": "Очищение, мочалки и щётки, увлажнение, дезодорант"},
            {"id": "hands_lips", "label": "Руки, губы и ноги", "hint": "Бальзам для губ, крем для рук и уход за стопами"},
            {"id": "grooming", "label": "Бритьё и депиляция", "hint": "Станок, средства до и после, уход за бородой"},
            {"id": "fragrance", "label": "Парфюмерия", "hint": "По желанию — не обязательный шаг ухода"},
            {"id": "makeup", "label": "Декоративная косметика", "hint": "По желанию — тон, тушь, губы"},
            {"id": "oral", "label": "Зубы", "hint": "Щётка, паста, нить и ополаскиватель"},
            {"id": "nails", "label": "Ногти", "hint": "Уход за ногтями и кутикулой, лак"},
        ],
        "cities": [{"id": key, "label": value[0]} for key, value in weather.CITIES.items()],
        "stores": [{"id": key, "label": label} for key, label in STORE_NAMES.items()],
        "slots": SLOT_METADATA,
        "domain_labels": DOMAIN_LABELS_RU,
        "genders": [
            {"id": "unspecified", "label": "Все средства"},
            {"id": "female", "label": "Женский"},
            {"id": "male", "label": "Мужской"},
            {"id": "other", "label": "Другой"},
        ],
        "gender_profiles": [
            {
                "id": "male",
                "label": "Мужской",
                "hint": "Акцент на лицо, волосы, тело, руки и бритьё/бороду (все универсальные средства доступны).",
                "starter_domains": GENDER_PROFILE_STARTER_DOMAINS["male"],
            },
            {
                "id": "female",
                "label": "Женский",
                "hint": "Акцент на лицо, волосы, тело, руки/губы, а также по желанию макияж и парфюм.",
                "starter_domains": GENDER_PROFILE_STARTER_DOMAINS["female"],
            },
            {
                "id": "individual",
                "label": "Все средства",
                "hint": "Женские, мужские и унисекс.",
                "starter_domains": GENDER_PROFILE_STARTER_DOMAINS["individual"],
            },
        ],
        "shaving_habits": [
            {"id": "unknown", "label": "Пропустить"},
            {"id": "none", "label": "Не бреюсь"},
            {"id": "face", "label": "Брею лицо"},
            {"id": "body", "label": "Брею тело"},
            {"id": "both", "label": "Лицо и тело"},
        ],
        "beard_options": [
            {"id": "unknown", "label": "Пропустить"},
            {"id": "no", "label": "Нет бороды"},
            {"id": "stubble", "label": "Щетина"},
            {"id": "beard", "label": "Борода"},
        ],
        "grooming_goals": [
            {"id": "shaving_comfort", "label": "Мягкое бритьё без порезов"},
            {"id": "aftershave_soothing", "label": "Успокоение после бритья"},
            {"id": "hair_removal", "label": "Депиляция кремом"},
            {"id": "beard_softening", "label": "Смягчение бороды / щетины"},
            {"id": "beard_styling", "label": "Аккуратная форма бороды"},
        ],
        "makeup_usage_options": [
            {"id": "unknown", "label": "Пропустить"},
            {"id": "no", "label": "Не использую"},
            {"id": "sometimes", "label": "Иногда"},
            {"id": "daily", "label": "Почти каждый день"},
        ],
        "price_tiers": [
            {"id": "economy", "label": "Экономно", "hint": "Если средства подходят одинаково, берём дешевле"},
            {"id": "balanced", "label": "Оптимально", "hint": "Лучшее совпадение по разумной цене"},
            {"id": "premium", "label": "Премиум", "hint": "Если средства подходят одинаково, берём известные марки дороже"},
        ],
        "complexities": [
            {"id": "minimal", "label": "Минимальная", "hint": "Только базовые шаги без лишних баночек"},
            {"id": "standard", "label": "Стандартная", "hint": "База + целевые средства под выбранные задачи"},
            {"id": "extended", "label": "Расширенная", "hint": "База + дополнительные шаги ухода"},
        ],
        "skin_types": [
            {"id": "unknown", "label": "Не знаю"},
            {"id": "normal", "label": "Нормальная"},
            {"id": "dry", "label": "Сухая"},
            {"id": "oily", "label": "Жирная"},
            {"id": "combination", "label": "Комбинированная"},
            {"id": "sensitive", "label": "Чувствительная"},
            {"id": "acne_prone", "label": "Склонная к высыпаниям"},
        ],
        "skincare_goals": [
            {"id": "hydration", "label": "Увлажнение"},
            {"id": "barrier_repair", "label": "Поддержка барьера"},
            {"id": "acne_control", "label": "Уход при высыпаниях"},
            {"id": "oil_control", "label": "Контроль блеска"},
            {"id": "pore_refining", "label": "Уход за порами"},
            {"id": "soothing", "label": "Снижение покраснений"},
            {"id": "brightening", "label": "Выравнивание тона"},
            {"id": "anti_aging", "label": "Антивозрастной уход"},
            {"id": "makeup_removal", "label": "Снятие макияжа / SPF"},
        ],
        "hair_types": [
            {"id": "unknown", "label": "Не знаю"},
            {"id": "straight", "label": "Прямые"},
            {"id": "wavy", "label": "Волнистые"},
            {"id": "curly", "label": "Кудрявые"},
            {"id": "coily", "label": "Очень кудрявые"},
        ],
        "hair_traits": [
            {"id": "oily_scalp", "label": "Жирная кожа головы"},
            {"id": "dry_scalp", "label": "Сухая кожа головы"},
            {"id": "fine", "label": "Тонкие"},
            {"id": "thick", "label": "Плотные / густые"},
            {"id": "damaged", "label": "Повреждённые"},
            {"id": "color_treated", "label": "Окрашенные"},
        ],
        "haircare_goals": [
            {"id": "scalp_health", "label": "Комфорт кожи головы"},
            {"id": "dandruff_control", "label": "Уход при перхоти"},
            {"id": "damage_repair", "label": "Восстановление длины"},
            {"id": "frizz_control", "label": "Снижение пушистости"},
            {"id": "hydration", "label": "Мягкость и увлажнение"},
            {"id": "volume", "label": "Объём у корней"},
            {"id": "hair_growth", "label": "Плотность волос"},
            {"id": "curl_definition", "label": "Поддержка завитков"},
            {"id": "heat_protection", "label": "Термозащита (фен/утюжок)"},
            {"id": "hair_styling", "label": "Укладка и фиксация"},
        ],
        "body_skin_types": [
            {"id": "unknown", "label": "Не знаю"},
            {"id": "normal", "label": "Нормальная"},
            {"id": "dry", "label": "Сухая"},
            {"id": "sensitive", "label": "Чувствительная"},
            {"id": "rough_bumpy", "label": "Неровная текстура / склонна к вросшим"},
            {"id": "oily", "label": "Склонная к высыпаниям"},
        ],
        "bodycare_goals": [
            {"id": "hydration", "label": "Увлажнение"},
            {"id": "barrier_repair", "label": "Восстановление сухой кожи"},
            {"id": "bath_accessories", "label": "Мочалка / щётка для душа"},
            {"id": "odor_control", "label": "Дезодорант / защита от запаха"},
            {"id": "rough_texture", "label": "Смягчение неровностей"},
            {"id": "body_acne", "label": "Уход при высыпаниях на теле"},
        ],
        "hands_lips_goals": [
            {"id": "lip_hydration", "label": "Бальзам для губ"},
            {"id": "hand_hydration", "label": "Крем для рук"},
            {"id": "foot_care", "label": "Уход за ногами и пятками"},
            {"id": "barrier_repair", "label": "Защита от сухости и ветра"},
        ],
        "oral_goals": [
            {"id": "whitening", "label": "Белизна"},
            {"id": "tooth_sensitivity", "label": "Чувствительные зубы"},
            {"id": "enamel_care", "label": "Укрепление эмали"},
            {"id": "gum_care", "label": "Здоровье дёсен"},
            {"id": "fresh_breath", "label": "Свежее дыхание"},
        ],
        "nails_goals": [
            {"id": "nail_strength", "label": "Укрепление ногтей"},
            {"id": "cuticle_care", "label": "Уход за кутикулой"},
            {"id": "nail_color", "label": "Цветной лак"},
        ],
        "fragrance_families": [
            {"id": "fresh", "label": "Свежие"},
            {"id": "citrus", "label": "Цитрусовые"},
            {"id": "woody", "label": "Древесные"},
            {"id": "floral", "label": "Цветочные"},
            {"id": "clean_musk", "label": "Чистый мускус"},
            {"id": "oriental", "label": "Восточные / пряные"},
            {"id": "gourmand", "label": "Сладкие / гурманские"},
        ],
        "fragrance_intensities": [
            {"id": "unknown", "label": "Не важно"},
            {"id": "light", "label": "Лёгкий, близко к коже"},
            {"id": "moderate", "label": "Умеренный шлейф"},
            {"id": "strong", "label": "Насыщенный и заметный"},
        ],
        "fragrance_occasions": [
            {"id": "daily_office", "label": "На каждый день / офис"},
            {"id": "evening", "label": "Вечер / особые случаи"},
            {"id": "sport_casual", "label": "Прогулки / спорт"},
            {"id": "all_season", "label": "Универсальный"},
        ],
        "makeup_goals": [
            {"id": "even_tone", "label": "Выровнять тон лица"},
            {"id": "defined_eyes", "label": "Ресницы и брови"},
            {"id": "lip_color", "label": "Лёгкий оттенок для губ"},
            {"id": "natural_look", "label": "Естественный макияж"},
        ],
        "makeup_finishes": [
            {"id": "unknown", "label": "Не знаю"},
            {"id": "natural", "label": "Естественный"},
            {"id": "dewy", "label": "Сияющий / влажный"},
            {"id": "matte", "label": "Матовый"},
        ],
        "makeup_coverages": [
            {"id": "unknown", "label": "Не знаю"},
            {"id": "sheer", "label": "Лёгкое"},
            {"id": "medium", "label": "Среднее"},
            {"id": "buildable", "label": "Наслаиваемое"},
        ],
        "avoidances": [
            {
                "id": "fragrance_sensitive",
                "label": "Без отдушек (по данным каталога)",
                "scope": "Исключает товары с отметкой наличия отдушек в каталоге.",
            },
            {
                "id": "pregnancy_unsafe",
                "label": "Без ретиноидов",
                "scope": "Исключает ретиноиды по базе каталога; при беременности обязательно сверьтесь с врачом.",
            },
            {
                "id": "sulfate_sensitive",
                "label": "Без жёстких сульфатов",
                "scope": "Исключает шампуни с пометкой сульфатов в каталоге.",
            },
            {
                "id": "fungal_acne",
                "label": "Без плотных масел и эфиров",
                "scope": "Ориентировочный фильтр каталога; не является медицинской проверкой.",
            },
            {
                "id": "silicone_free",
                "label": "Без силиконов (по каталогу)",
                "scope": "Исключает позиции с пометкой силиконов.",
            },
            {
                "id": "alcohol_sensitive",
                "label": "Без денатурированного спирта",
                "scope": "Исключает средства с пометкой простого спирта.",
            },
        ],
        "currency": {
            "default": "KZT",
            "supported": ["KZT", "USD"],
            "demo_kzt_per_usd": DEMO_KZT_PER_USD,
            "disclosure": FX_DISCLOSURE_RU,
        },
        "catalog_count": len(catalog.products),
    }


@app.get("/api/catalog")
def list_catalog(
    domain: Optional[str] = Query(default=None),
    category: Optional[str] = Query(default=None),
    brand: Optional[str] = Query(default=None),
    min_price: Optional[float] = Query(default=None, ge=0.0),
    max_price: Optional[float] = Query(default=None, ge=0.0),
    max_price_display: Optional[float] = Query(default=None, ge=0.0),
    q: Optional[str] = Query(default=None),
    direct_only: bool = Query(default=False),
    store: Optional[StoreId] = Query(default=None),
    gender: Optional[GenderOption] = Query(default=None),
    sort: Optional[str] = Query(default="default"),
    offset: int = Query(default=0, ge=0),
    limit: Optional[int] = Query(default=None, ge=1, le=200),
    currency: CurrencyCode = Query(default="KZT"),
) -> dict:
    catalog = get_catalog()
    effective_max_usd = max_price
    if max_price_display is not None:
        conv = currency_to_usd(max_price_display, currency)
        effective_max_usd = min(effective_max_usd, conv) if effective_max_usd is not None else conv

    items = catalog.filter_products(
        domain=domain,
        category=category,
        brand=brand,
        min_price=min_price,
        max_price=effective_max_usd,
        query=q,
        stores={STORE_NAMES[store]} if store else None,
        gender=gender,
    )
    if direct_only:
        items = [p for p in items if p.link_type == "direct_product" and p.product_url]
    if sort == "price_asc":
        items.sort(key=lambda p: (p.price_usd, p.name))
    elif sort == "price_desc":
        items.sort(key=lambda p: (-p.price_usd, p.name))
    elif sort == "name":
        items.sort(key=lambda p: p.name.lower())
    else:
        # Prioritize products with verified photos & direct store links slightly while keeping clean domain order
        items.sort(key=lambda p: (0 if p.image_url else 1, SLOT_METADATA.get(p.category, {"order": 99})["order"], p.price_usd))

    total_count = len(items)
    sliced = items[offset : offset + limit] if limit is not None else items[offset:]
    has_more = (offset + len(sliced)) < total_count
    brands = catalog.list_brands(domain=domain, category=category)

    return {
        "count": len(sliced),
        "total_count": total_count,
        "offset": offset,
        "limit": limit,
        "has_more": has_more,
        "brands": brands,
        "currency": currency,
        "products": [
            {
                **p.model_dump(),
                "domain_label": DOMAIN_LABELS_RU[p.domain],
                "category_label": SLOT_METADATA[p.category]["label"],
                "display_price": format_amount_from_usd(p.price_usd, currency),
                "usage_time_ru": localize_usage_time(p.usage_time),
                "key_ingredients_ru": [humanize_ingredient(i) for i in p.key_ingredients],
            }
            for p in sliced
        ],
    }


@app.get("/api/products/search")
def search_products(
    q: Optional[str] = Query(default=None),
    domain: Optional[str] = Query(default=None),
    category: Optional[str] = Query(default=None),
    brand: Optional[str] = Query(default=None),
    max_price_display: Optional[float] = Query(default=None, ge=0.0),
    direct_only: bool = Query(default=False),
    shelf_only: bool = Query(default=False),
    store: Optional[StoreId] = Query(default=None),
    gender: Optional[GenderOption] = Query(default=None),
    sort: Optional[str] = Query(default="default"),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=24, ge=1, le=200),
    currency: Optional[CurrencyCode] = Query(default=None),
    authorization: Optional[str] = Header(default=None),
    x_workspace_id: Optional[str] = Header(default=None),
) -> dict:
    """Search products synchronized live with the user's SQLite workspace (shelf, routine, memories)."""
    catalog = get_catalog()
    local_store = _get_store()
    ws_id, _, persisted = _resolve_workspace(authorization, x_workspace_id, local_store)

    shelf_by_pid: dict[str, dict[str, Any]] = {}
    custom_shelf_items: list[dict[str, Any]] = []
    routine_pids: set[str] = set()
    routine_names: set[str] = set()
    blocked_map: dict[str, str] = {}
    active_currency: CurrencyCode = currency or "KZT"

    if persisted and ws_id:
        ws_state = local_store.get_workspace_state(ws_id)
        if currency is None and ws_state.get("currency") in ("KZT", "USD"):
            active_currency = ws_state["currency"]
        for it in ws_state.get("shelf") or []:
            pid = it.get("product_id")
            if pid:
                # Prefer active "using" or "wishlist" record if duplicates exist
                prev = shelf_by_pid.get(pid)
                if prev is None or (prev.get("status") != "using" and it.get("status") == "using"):
                    shelf_by_pid[pid] = it
            else:
                custom_shelf_items.append(it)
        routine_obj = ws_state.get("routine") or {}
        for step in routine_obj.get("steps") or []:
            if step.get("product_id"):
                routine_pids.add(step["product_id"])
            if step.get("name"):
                routine_names.add(step["name"].lower())
        memories = local_store.list_memories(ws_id)
        for mem in describe(catalog, memories):
            if mem["kind"] == "like":
                continue
            for pid in mem.get("product_ids", []):
                blocked_map.setdefault(pid, mem["text"])

    effective_max_usd = currency_to_usd(max_price_display, active_currency) if max_price_display is not None else None
    stores_set = {STORE_NAMES[store]} if store else None

    # First filter without domain/category so category chips reflect accurate live totals
    base_items = catalog.filter_products(
        brand=brand,
        max_price=effective_max_usd,
        query=q,
        stores=stores_set,
        gender=gender,
    )
    if direct_only:
        base_items = [p for p in base_items if p.link_type == "direct_product" and p.product_url]

    def _custom_matches(it: dict[str, Any], check_domain: bool = True) -> bool:
        if direct_only or stores_set:
            return False
        if check_domain and domain and it.get("domain") != domain:
            return False
        if check_domain and category and it.get("category") != category:
            return False
        if brand and (it.get("brand") or "").lower() != brand.lower():
            return False
        if effective_max_usd is not None and it.get("price_usd") is not None and it["price_usd"] > effective_max_usd:
            return False
        if q:
            haystack = (
                f"{it.get('brand', '')} {it.get('name', '')} {it.get('domain', '')} {it.get('category', '')} "
                f"{DOMAIN_LABELS_RU.get(it.get('domain', ''), '')} "
                f"{SLOT_METADATA.get(it.get('category', ''), {}).get('label', '')} "
                f"{' '.join(it.get('key_ingredients') or [])} {it.get('notes', '')}"
            ).lower()
            q_tokens = [tok for tok in re.findall(r"[a-zа-яё0-9]+", q.strip().lower()) if len(tok) >= 2]
            if q_tokens and not all(tok in haystack for tok in q_tokens):
                return False
        return True

    if shelf_only:
        base_items = [p for p in base_items if p.id in shelf_by_pid and shelf_by_pid[p.id].get("status") in ("using", "wishlist")]

    matching_custom_base = [it for it in custom_shelf_items if _custom_matches(it, check_domain=False)]
    domain_counts: dict[str, int] = {}
    for p in base_items:
        domain_counts[p.domain] = domain_counts.get(p.domain, 0) + 1
    for it in matching_custom_base:
        dom = it.get("domain")
        if dom:
            domain_counts[dom] = domain_counts.get(dom, 0) + 1

    filtered_catalog = [
        p for p in base_items
        if (not domain or p.domain == domain) and (not category or p.category == category)
    ]
    filtered_custom = [it for it in matching_custom_base if _custom_matches(it, check_domain=True)]

    q_norm = (q or "").strip().lower()

    def _relevance(name: str, item_brand: str, pid: Optional[str]) -> tuple:
        nl = name.lower()
        bl = item_brand.lower()
        exact = 0 if (q_norm and (nl.startswith(q_norm) or bl.startswith(q_norm))) else (
            1 if (q_norm and (q_norm in nl or q_norm in bl)) else 2
        )
        in_user_db = 0 if (pid is None or pid in shelf_by_pid or pid in routine_pids) else 1
        return (exact, in_user_db)

    combined: list[dict[str, Any]] = []
    for it in filtered_custom:
        price_val = float(it["price_usd"]) if it.get("price_usd") is not None else 0.0
        cat_id = it.get("category") or "cleanser"
        dom_id = it.get("domain") or "skincare"
        combined.append({
            "id": it["id"],
            "name": it["name"],
            "brand": it.get("brand") or "",
            "domain": dom_id,
            "category": cat_id,
            "price_usd": price_val,
            "size_ml": None,
            "variant_label": "",
            "store_name": "",
            "product_url": "",
            "link_type": "custom",
            "image_url": "",
            "rating": None,
            "gender_focus": "unisex",
            "domain_label": DOMAIN_LABELS_RU.get(dom_id, dom_id),
            "category_label": SLOT_METADATA.get(cat_id, {}).get("label", cat_id),
            "display_price": format_amount_from_usd(price_val, active_currency) if it.get("price_usd") is not None else "",
            "usage_time_ru": localize_usage_time(it.get("usage_time") or ""),
            "key_ingredients_ru": [humanize_ingredient(i) for i in (it.get("key_ingredients") or [])],
            "shelf_status": it.get("status"),
            "shelf_item_id": it["id"],
            "in_routine": it["name"].lower() in routine_names,
            "blocked_reason": None,
            "source": "custom_shelf",
            "_sort_rel": _relevance(it["name"], it.get("brand") or "", None),
            "_has_img": 1,
            "_slot_order": SLOT_METADATA.get(cat_id, {"order": 99})["order"],
        })

    for p in filtered_catalog:
        sh = shelf_by_pid.get(p.id)
        combined.append({
            **p.model_dump(),
            "domain_label": DOMAIN_LABELS_RU[p.domain],
            "category_label": SLOT_METADATA[p.category]["label"],
            "display_price": format_amount_from_usd(p.price_usd, active_currency),
            "usage_time_ru": localize_usage_time(p.usage_time),
            "key_ingredients_ru": [humanize_ingredient(i) for i in p.key_ingredients],
            "shelf_status": sh.get("status") if sh else None,
            "shelf_item_id": sh.get("id") if sh else None,
            "in_routine": p.id in routine_pids,
            "blocked_reason": blocked_map.get(p.id),
            "source": "catalog",
            "_sort_rel": _relevance(p.name, p.brand, p.id),
            "_has_img": 0 if p.image_url else 1,
            "_slot_order": SLOT_METADATA.get(p.category, {"order": 99})["order"],
        })

    if sort == "price_asc":
        combined.sort(key=lambda item: (item["price_usd"], item["name"].lower()))
    elif sort == "price_desc":
        combined.sort(key=lambda item: (-item["price_usd"], item["name"].lower()))
    elif sort == "name":
        combined.sort(key=lambda item: item["name"].lower())
    else:
        combined.sort(key=lambda item: (item["_sort_rel"], item["_has_img"], item["_slot_order"], item["price_usd"]))

    total_count = len(combined)
    sliced = combined[offset : offset + limit]
    for item in sliced:
        item.pop("_sort_rel", None)
        item.pop("_has_img", None)
        item.pop("_slot_order", None)

    brands = catalog.list_brands(domain=domain, category=category)
    return {
        "count": len(sliced),
        "total_count": total_count,
        "offset": offset,
        "limit": limit,
        "has_more": (offset + len(sliced)) < total_count,
        "brands": brands,
        "domain_counts": domain_counts,
        "all_domains_total": sum(domain_counts.values()),
        "synced_with_db": bool(persisted and ws_id),
        "currency": active_currency,
        "products": sliced,
    }


# --- Personal Accounts & Auth ---

@app.post("/api/auth/register")
def register_account(payload: RegisterRequest, x_workspace_id: Optional[str] = Header(default=None)) -> dict:
    store = _get_store()
    try:
        login = validate_login(payload.login)
        password = validate_password(payload.password)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    pw_hash = hash_password(password)
    try:
        user = store.create_user(
            login=login,
            display_name=payload.display_name,
            gender_profile=payload.gender_profile,
            password_hash=pw_hash,
            guest_id=x_workspace_id if x_workspace_id and x_workspace_id.startswith("ws-")
            and _workspace_id(x_workspace_id) == x_workspace_id else None,
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))

    raw_token, token_hash = generate_session_token()
    store.create_session(user["id"], token_hash)
    ws_payload = _build_workspace_payload(store, user["workspace_id"], account=user)
    return {"token": raw_token, "user": user, "workspace": ws_payload}


# Single-process local server. Shared deployments need a shared rate limiter.
_login_windows = OrderedDict()
_login_lock = Lock()


@app.post("/api/auth/login")
def login_account(payload: LoginRequest, request: Request) -> dict:
    store = _get_store()
    login = normalize_login(payload.login)
    key = (request.client.host if request.client else "local", login)
    with _login_lock:
        now = monotonic()
        start, count = _login_windows.get(key, (now, 0))
        if now - start >= 60:
            start, count = now, 0
        if count >= 5:
            raise HTTPException(status_code=429, detail="Слишком много попыток. Повторите через минуту.",
                                headers={"Retry-After": str(int(60 - now + start) + 1)})
        _login_windows[key] = (start, count + 1)
        _login_windows.move_to_end(key)
        if len(_login_windows) > 4096:
            _login_windows.popitem(last=False)
    user_rec = store.get_user_auth_by_login(login)
    if not user_rec or not verify_password(payload.password, user_rec["password_hash"]):
        raise HTTPException(status_code=401, detail="Неверный логин/email или пароль.")

    with _login_lock:
        _login_windows.pop(key, None)
    user = {k: v for k, v in user_rec.items() if k != "password_hash"}
    raw_token, token_hash = generate_session_token()
    store.create_session(user["id"], token_hash)
    ws_payload = _build_workspace_payload(store, user["workspace_id"], account=user)
    return {"token": raw_token, "user": user, "workspace": ws_payload}


@app.post("/api/auth/password")
def change_password(payload: PasswordChangeRequest, authorization: Optional[str] = Header(default=None)) -> dict:
    store = _get_store()
    user = _resolve_auth_user(authorization, store)
    if not user:
        raise HTTPException(status_code=401, detail="Войдите в аккаунт повторно.")
    record = store.get_user_auth_by_login(user["login"])
    if not record or not verify_password(payload.current_password, record["password_hash"]):
        raise HTTPException(status_code=400, detail="Неверный текущий пароль.")
    if payload.current_password == payload.new_password:
        raise HTTPException(status_code=400, detail="Новый пароль должен отличаться от текущего.")
    if not store.change_password(user["id"], record["password_hash"], hash_password(payload.new_password)):
        raise HTTPException(status_code=409, detail="Пароль уже изменён. Войдите заново.")
    return {"logged_out": True}


@app.post("/api/auth/logout")
def logout_account(authorization: Optional[str] = Header(default=None)) -> dict:
    store = _get_store()
    raw_token = extract_bearer_token(authorization)
    if raw_token:
        store.delete_session(hash_session_token(raw_token))
    return {"logged_out": True}


@app.get("/api/auth/me")
def get_current_account(authorization: Optional[str] = Header(default=None)) -> dict:
    store = _get_store()
    user = _resolve_auth_user(authorization, store)
    return {"authenticated": user is not None, "user": user}


@app.patch("/api/auth/profile-mode")
def update_account_profile_mode(
    payload: AccountProfileModeUpdate,
    authorization: Optional[str] = Header(default=None),
) -> dict:
    store = _get_store()
    user = _resolve_auth_user(authorization, store)
    if not user:
        raise HTTPException(status_code=401, detail="Войдите в аккаунт, чтобы изменить режим профиля.")
    updated = store.update_user_gender_profile(user["id"], payload.gender_profile)
    _rebuild_plan(store, user["workspace_id"])
    return {
        "user": updated,
        "workspace": _build_workspace_payload(store, user["workspace_id"], account=updated),
    }


# --- Persistent Workspace ---

def _build_workspace_payload(
    store: LocalStore,
    ws_id: str,
    account: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    catalog = get_catalog()
    state = store.get_workspace_state(ws_id)
    state["shelf"] = _enrich_shelf_items(state["shelf"], catalog)
    state["routine"] = _enrich_routine_steps_from_catalog(state["routine"], catalog)
    llm_cfg = settings.resolve_chat_llm()
    state["llm_configured"] = llm_cfg["configured"]
    state["llm_provider"] = llm_cfg["provider"]
    state["llm_model"] = llm_cfg["model"]
    state["fx_disclosure"] = FX_DISCLOSURE_RU
    state["demo_kzt_per_usd"] = DEMO_KZT_PER_USD
    state["account"] = account or store.get_user_by_workspace(ws_id)
    state["share"] = store.get_share(ws_id)
    state["memories"] = describe(catalog, store.list_memories(ws_id))
    for item in state["shelf"]:
        item["allergy_hits"] = own_item_hits(item, state["memories"], catalog.by_id.get(item.get("product_id") or ""))
    return state


@app.get("/api/workspace")
def get_workspace(
    authorization: Optional[str] = Header(default=None),
    x_workspace_id: Optional[str] = Header(default=None),
) -> dict:
    store = _get_store()
    ws_id, user, _ = _resolve_workspace(authorization, x_workspace_id, store)
    state = store.get_workspace_state(ws_id)
    if state["profile"] and state["routine"]:
        # Plans saved before the filter existed can still hold products for the other gender.
        catalog, gender = get_catalog(), state["profile"].get("gender")
        products = (catalog.by_id.get(s["product_id"]) for s in state["routine"]["steps"] if s["status"] == "recommended")
        if any(p and not suits_gender(p, gender) and state["pinned_slots"].get(p.category) != p.id for p in products):
            _rebuild_plan(store, ws_id)
    return _build_workspace_payload(store, ws_id, account=user)


@app.put("/api/workspace/audience")
def update_audience(
    payload: AudienceUpdate,
    authorization: Optional[str] = Header(default=None),
    x_workspace_id: Optional[str] = Header(default=None),
) -> dict:
    """Whose products to show: women's, men's or all. Unisex ones are always included."""
    store = _get_store()
    ws_id, user, _ = _resolve_workspace(authorization, x_workspace_id, store)
    store.set_gender(ws_id, payload.gender)
    if user:
        mode = payload.gender if payload.gender in ("male", "female") else "individual"
        user = store.update_user_gender_profile(user["id"], mode)
    catalog = get_catalog()
    pins = {slot: pid for slot, pid in store.get_pinned_slots(ws_id).items()
            if pid not in catalog.by_id or suits_gender(catalog.by_id[pid], payload.gender)}
    store.set_pinned_slots(ws_id, pins)
    _rebuild_plan(store, ws_id)
    return _build_workspace_payload(store, ws_id, account=user)


@app.put("/api/workspace/city")
def update_city(
    payload: CityUpdate,
    authorization: Optional[str] = Header(default=None),
    x_workspace_id: Optional[str] = Header(default=None),
) -> dict:
    if payload.city and payload.city not in weather.CITIES:
        raise HTTPException(status_code=400, detail="Такого города нет в списке.")
    store = _get_store()
    ws_id, _, _ = _resolve_workspace(authorization, x_workspace_id, store)
    store.set_city(ws_id, payload.city or None)
    return {"city": payload.city or None}


@app.put("/api/workspace/identity")
def update_identity(
    payload: WorkspaceIdentityUpdate,
    authorization: Optional[str] = Header(default=None),
    x_workspace_id: Optional[str] = Header(default=None),
) -> dict:
    store = _get_store()
    ws_id, _, _ = _resolve_workspace(authorization, x_workspace_id, store)
    ident = store.update_identity(
        ws_id,
        display_name=payload.display_name,
        avatar_data_url=payload.avatar_data_url,
        remove_avatar=payload.remove_avatar,
        bio=payload.bio,
    )
    return {
        "workspace_id": ws_id,
        "display_name": ident["display_name"],
        "avatar_data_url": ident["avatar_data_url"],
        "bio": ident["bio"],
    }


@app.put("/api/workspace/stores")
def update_stores(
    payload: StoresUpdate,
    authorization: Optional[str] = Header(default=None),
    x_workspace_id: Optional[str] = Header(default=None),
) -> dict:
    """Save preferred stores and rebuild the current plan from them."""
    store = _get_store()
    ws_id, user, _ = _resolve_workspace(authorization, x_workspace_id, store)
    stores = list(dict.fromkeys(payload.stores))
    if len(stores) == len(STORE_NAMES):
        stores = []  # every store is the same as no restriction
    saved = store.set_stores(ws_id, stores)
    state = store.get_workspace_state(ws_id)
    if saved and state["routine"]:
        profile = _enrich_profile_with_workspace(UserProfile(**saved), store, ws_id, merge_shelf=True)
        routine = _get_agent().build_routine(profile)
        store.save_routine(ws_id, routine.model_dump())
    return _build_workspace_payload(store, ws_id, account=user)


@app.put("/api/workspace/price-tier")
def update_price_tier(
    payload: PriceTierUpdate,
    authorization: Optional[str] = Header(default=None),
    x_workspace_id: Optional[str] = Header(default=None),
) -> dict:
    """Save the price level and rebuild the current plan with it. The budget stays the same."""
    store = _get_store()
    ws_id, user, _ = _resolve_workspace(authorization, x_workspace_id, store)
    saved = store.update_profile(ws_id, price_tier=payload.price_tier)
    if saved and store.get_workspace_state(ws_id)["routine"]:
        profile = _enrich_profile_with_workspace(UserProfile(**saved), store, ws_id, merge_shelf=True)
        store.save_routine(ws_id, _get_agent().build_routine(profile).model_dump())
    return _build_workspace_payload(store, ws_id, account=user)


@app.put("/api/workspace/phototype")
def update_phototype(
    payload: PhototypeUpdate,
    authorization: Optional[str] = Header(default=None),
    x_workspace_id: Optional[str] = Header(default=None),
) -> dict:
    """Save the skin tone and phototype and rebuild the plan: the SPF may change."""
    store = _get_store()
    ws_id, user, _ = _resolve_workspace(authorization, x_workspace_id, store)
    saved = store.update_profile(ws_id, **payload.model_dump())
    if saved and store.get_workspace_state(ws_id)["routine"]:
        profile = _enrich_profile_with_workspace(UserProfile(**saved), store, ws_id, merge_shelf=True)
        store.save_routine(ws_id, _get_agent().build_routine(profile).model_dump())
    return _build_workspace_payload(store, ws_id, account=user)


# --- Public profile link ---

@app.put("/api/workspace/share")
def save_share(
    payload: ShareSettings,
    authorization: Optional[str] = Header(default=None),
    x_workspace_id: Optional[str] = Header(default=None),
) -> dict:
    store = _get_store()
    ws_id, _, _ = _resolve_workspace(authorization, x_workspace_id, store)
    return store.save_share(ws_id, payload.model_dump())


@app.delete("/api/workspace/share")
def delete_share(
    authorization: Optional[str] = Header(default=None),
    x_workspace_id: Optional[str] = Header(default=None),
) -> dict:
    store = _get_store()
    ws_id, _, _ = _resolve_workspace(authorization, x_workspace_id, store)
    store.delete_share(ws_id)
    return {"deleted": True}


SHARED_ITEM_FIELDS = (
    "name", "domain", "category", "size_ml", "variant_label", "image_url", "store_name", "product_url", "link_type",
)


def _shared_item(item: dict[str, Any], category: str) -> dict[str, Any]:
    """Copy only harmless product fields: no notes, dates, prices paid or internal ids."""
    return {**{key: item.get(key) for key in SHARED_ITEM_FIELDS}, "category": category}


@app.get("/api/shared/{token}")
def read_shared_profile(token: str, response: Response) -> dict:
    store = _get_store()
    share = store.find_share(token)
    if not share:
        raise HTTPException(status_code=404, detail="Ссылка не работает: владелец её отключил или адрес неполный.")
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Robots-Tag"] = "noindex"
    state = _build_workspace_payload(store, share["workspace_id"])
    shown = ShareSettings(**share["settings"])
    profile = state["profile"] or {}
    public: dict[str, Any] = {
        "display_name": state["display_name"],
        "avatar_data_url": state["avatar_data_url"],
        "bio": state["bio"],
        "shelf": None,
        "plan": None,
        "about": None,
    }
    if shown.show_shelf:
        public["shelf"] = [_shared_item(it, it["category"]) for it in state["shelf"] if it["status"] == "using"]
    if shown.show_plan and state["routine"]:
        public["plan"] = [_shared_item(st, st["slot"]) for st in state["routine"]["steps"] if st["status"] == "recommended"]
    if shown.show_about:
        public["about"] = {"skin_type": profile.get("skin_type"), "hair_type": profile.get("hair_type")}
    return public


@app.put("/api/workspace/currency")
def update_currency(
    payload: WorkspaceCurrencyUpdate,
    authorization: Optional[str] = Header(default=None),
    x_workspace_id: Optional[str] = Header(default=None),
) -> dict:
    store = _get_store()
    ws_id, user, _ = _resolve_workspace(authorization, x_workspace_id, store)
    store.set_currency(ws_id, payload.currency)
    state = store.get_workspace_state(ws_id)
    if state["routine"]:
        updated_routine = _reformat_routine_currency(state["routine"], payload.currency, state["profile"])
        store.save_routine(ws_id, updated_routine)
    return _build_workspace_payload(store, ws_id, account=user)


@app.post("/api/workspace/reset")
def reset_workspace(
    authorization: Optional[str] = Header(default=None),
    x_workspace_id: Optional[str] = Header(default=None),
) -> dict:
    store = _get_store()
    ws_id, user, _ = _resolve_workspace(authorization, x_workspace_id, store)
    store.reset_workspace(ws_id)
    if user:
        store.update_identity(ws_id, display_name=user["display_name"])
    return _build_workspace_payload(store, ws_id, account=user)


# --- Owned Product Recognition ---

@app.post("/api/owned/resolve", response_model=OwnedResolutionResult)
def resolve_owned(
    item: OwnedProductInput,
    currency: CurrencyCode = Query(default="KZT"),
) -> OwnedResolutionResult:
    catalog = get_catalog()
    return catalog.inspect_owned_input(item, currency=currency)


# --- Shelf Management ---

@app.get("/api/shelf")
def list_shelf(
    status: Optional[str] = Query(default=None),
    authorization: Optional[str] = Header(default=None),
    x_workspace_id: Optional[str] = Header(default=None),
) -> dict:
    store = _get_store()
    ws_id, _, _ = _resolve_workspace(authorization, x_workspace_id, store)
    catalog = get_catalog()
    items = _enrich_shelf_items(store.list_shelf_items(ws_id), catalog)
    if status:
        items = [it for it in items if it["status"] == status]
    return {"count": len(items), "items": items}


@app.post("/api/shelf")
def create_shelf_item(
    payload: ShelfItemCreate,
    authorization: Optional[str] = Header(default=None),
    x_workspace_id: Optional[str] = Header(default=None),
) -> dict:
    store = _get_store()
    ws_id, _, _ = _resolve_workspace(authorization, x_workspace_id, store)
    catalog = get_catalog()

    record: dict[str, Any]
    if payload.product_id and payload.product_id in catalog.by_id:
        p = catalog.by_id[payload.product_id]
        record = {
            "product_id": p.id,
            "name": payload.name or p.name,
            "brand": payload.brand or p.brand,
            "domain": p.domain,
            "category": p.category,
            "status": payload.status,
            "in_active_routine": payload.in_active_routine if payload.in_active_routine is not None else (payload.status == "using"),
            "opened_date": payload.opened_date,
            "pao_months": payload.pao_months,
            "notes": payload.notes,
            "price_usd": payload.price_usd if payload.price_usd is not None else p.price_usd,
            "estimated_days_supply": payload.estimated_days_supply or p.estimated_days_supply,
            "ingredients_known": True,
            "key_ingredients": list(p.key_ingredients),
            "usage_time": payload.usage_time or localize_usage_time(p.usage_time),
        }
    else:
        if not payload.name or not payload.name.strip():
            raise HTTPException(status_code=400, detail="Укажите название средства.")
        if not payload.category or payload.category not in SLOT_METADATA:
            raise HTTPException(
                status_code=400,
                detail="Для средства вне каталога нужно явно выбрать категорию.",
            )
        meta = SLOT_METADATA[payload.category]
        ings = list(dict.fromkeys(payload.key_ingredients or []))
        ing_known = bool(payload.ingredients_known) if payload.ingredients_known is not None else bool(ings)
        record = {
            "product_id": None,
            "name": payload.name.strip(),
            "brand": payload.brand.strip() or "Добавлено вручную",
            "domain": payload.domain or meta["domain"],
            "category": payload.category,
            "status": payload.status,
            "in_active_routine": payload.in_active_routine if payload.in_active_routine is not None else (payload.status == "using"),
            "opened_date": payload.opened_date,
            "pao_months": payload.pao_months,
            "notes": payload.notes,
            "price_usd": payload.price_usd,
            "estimated_days_supply": payload.estimated_days_supply,
            "ingredients_known": ing_known,
            "key_ingredients": ings,
            "usage_time": payload.usage_time or "По необходимости",
        }

    saved = store.upsert_shelf_item(ws_id, record)
    enriched_saved = _enrich_shelf_items([saved], catalog)[0]

    # If user marked a currently recommended product as "using" (Купил / Уже есть), update active routine immediately
    state = store.get_workspace_state(ws_id)
    updated_routine = None
    if state["profile"] and state["routine"]:
        prof = UserProfile(**state["profile"])
        rout = RoutineResponse(**state["routine"])
        changed = False
        if saved["status"] == "using" and saved["in_active_routine"]:
            for idx, st in enumerate(rout.steps):
                if (saved["product_id"] and st.product_id == saved["product_id"]) or (
                    st.slot == saved["category"] and st.status == "recommended"
                ):
                    rout.steps[idx] = st.model_copy(
                        update={
                            "status": "owned",
                            "product_id": saved["product_id"] or saved["id"],
                            "name": saved["name"],
                            "brand": saved["brand"],
                            "variant_label": enriched_saved.get("variant_label", ""),
                            "size_ml": enriched_saved.get("size_ml"),
                            "image_url": enriched_saved.get("image_url"),
                            "image_source": enriched_saved.get("image_source"),
                            "store_name": enriched_saved.get("store_name", ""),
                            "product_url": enriched_saved.get("product_url"),
                            "link_type": enriched_saved.get("link_type"),
                            "effective_cost_usd": 0.0,
                            "monthly_cost_usd": 0.0,
                            "ingredients_known": saved["ingredients_known"],
                            "compatibility_verified": saved["ingredients_known"],
                            "key_ingredients": saved["key_ingredients"],
                            "shelf_item_id": saved["id"],
                            "match_reasons": ["Уже есть на вашей полке — исключено из новых расходов"],
                            "rationale": "Отмечено как уже имеющееся средство (0 новых трат).",
                        }
                    )
                    changed = True
                    break
        if changed:
            rout = _recalculate_routine_from_steps(rout, prof, catalog, _get_agent(), state["pinned_slots"])
            store.save_routine(ws_id, rout.model_dump())
            updated_routine = rout.model_dump()

    return {"item": enriched_saved, "routine": updated_routine}


@app.patch("/api/shelf/{item_id}")
def update_shelf_item(
    item_id: str,
    payload: ShelfItemUpdate,
    authorization: Optional[str] = Header(default=None),
    x_workspace_id: Optional[str] = Header(default=None),
) -> dict:
    store = _get_store()
    ws_id, _, _ = _resolve_workspace(authorization, x_workspace_id, store)
    existing = store.get_shelf_item(ws_id, item_id)
    if not existing:
        raise HTTPException(status_code=404, detail="Средство на полке не найдено.")

    updates = payload.model_dump(exclude_unset=True)
    if "category" in updates and updates["category"] in SLOT_METADATA:
        updates.setdefault("domain", SLOT_METADATA[updates["category"]]["domain"])
    merged = {**existing, **updates}
    saved = store.upsert_shelf_item(ws_id, merged)
    if existing["status"] == "using" and saved["status"] != "using":
        _refill_plan(store, ws_id)
    return {"item": saved}


def _refill_plan(store: LocalStore, ws_id: str) -> None:
    """A product left the shelf: put its step back on the shopping list and keep the other choices."""
    state = store.get_workspace_state(ws_id)
    if not state["profile"] or not state["routine"]:
        return
    old = RoutineResponse(**state["routine"])
    profile = _enrich_profile_with_workspace(UserProfile(**state["profile"]), store, ws_id, merge_shelf=True)
    kept = {s.slot: s.product_id for s in old.steps if s.status == "recommended"}
    routine = _get_agent().build_routine(
        profile.model_copy(update={"pinned_slots": {**kept, **state["pinned_slots"]}}), force_fast_local=True)
    for step in routine.steps:
        step.is_pinned = state["pinned_slots"].get(step.slot) == step.product_id
        if not step.is_pinned:
            step.match_reasons = [r for r in step.match_reasons if r != "Закреплено вами"]
    store.save_routine(ws_id, routine.model_dump())


@app.delete("/api/shelf/{item_id}")
def delete_shelf_item(
    item_id: str,
    authorization: Optional[str] = Header(default=None),
    x_workspace_id: Optional[str] = Header(default=None),
) -> dict:
    store = _get_store()
    ws_id, _, _ = _resolve_workspace(authorization, x_workspace_id, store)
    ok = store.delete_shelf_item(ws_id, item_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Средство на полке не найдено.")
    return {"deleted": True, "id": item_id}


# --- Today: marks, running out, purchases, analogues ---

def _check_day(day: date, back_days: int) -> None:
    """The browser sends its local date, so allow the neighbouring day of another time zone."""
    today = datetime.now(timezone.utc).date()
    if not today - timedelta(days=back_days) <= day <= today + timedelta(days=1):
        raise HTTPException(status_code=400, detail="Проверьте дату: она слишком далеко от сегодняшней.")


def _find_analogs(reference: dict[str, Any], store: LocalStore, ws_id: str, limit: int = 4) -> list[dict[str, Any]]:
    """Cheaper products that also pass the user's stores, allergies, restrictions and compatibility checks."""
    state = store.get_workspace_state(ws_id)
    profile = UserProfile(**state["profile"]) if state["profile"] else UserProfile(currency=state["currency"])
    profile = _enrich_profile_with_workspace(profile, store, ws_id, merge_shelf=True)
    agent, catalog = _get_agent(), get_catalog()
    own = catalog.by_id.get(reference.get("product_id") or "")
    allowed = agent.retriever.retrieve(
        profile=profile, domain=reference["domain"], category=reference["category"], top_k=200,
        exclude_ids={own.id} if own else None,
    )
    others = [o for o in profile.owned_products if o.shelf_item_id != reference.get("id") and o.category != reference["category"]]
    resolved, _ = catalog.resolve_owned_products(others, currency=profile.currency)
    refs = [owned_to_ref(o) for o in resolved]
    safe = [c.product for c in allowed if not agent.compatibility.has_high_conflict_with_any(product_to_ref(c.product), refs)]
    return rank_analogs({**reference, "target_goals": own.target_goals if own else []}, safe, limit)


@app.get("/api/today")
def get_today(
    day: date = Query(...),
    authorization: Optional[str] = Header(default=None),
    x_workspace_id: Optional[str] = Header(default=None),
) -> dict:
    store = _get_store()
    ws_id, _, _ = _resolve_workspace(authorization, x_workspace_id, store)
    _check_day(day, back_days=7)
    shelf = _enrich_shelf_items(store.list_shelf_items(ws_id), get_catalog())
    items, marks = active_items(shelf), store.list_care_marks(ws_id)
    finished = store.list_care_days(ws_id)
    done_today = {(m["period"], m["item_id"]) for m in marks if m["day"] == day.isoformat()}
    week = [day - timedelta(days=i) for i in range(6, -1, -1)]
    ends = []
    using = [it for it in shelf if it["status"] == "using"]
    for it in using:
        # The same list that "Варианты" opens, so the summary never disagrees with it.
        ends.append({"item_id": it["id"], **forecast(it, marks, day),
                     "analog_saving_usd": best_saving(_find_analogs(it, store, ws_id))})
    saving = sum(e["analog_saving_usd"] for e in ends)
    ends.sort(key=lambda e: e.get("days_left", 10**6))
    return {
        "day": day.isoformat(),
        "periods": {
            period: [
                {"item_id": it["id"], "done": (period, it["id"]) in done_today, "weekly": weekly_uses(it) is not None}
                for it in items if period in periods_for(it)
            ]
            for period in ("am", "pm", "any")
        },
        "week": [
            {"day": d.isoformat(), **{p: any(f["day"] == d.isoformat() and f["period"] == p for f in finished) for p in ("am", "pm")}}
            for d in week
        ],
        "streak": streak({f["day"] for f in finished}, day),
        "soon_days": SOON_DAYS,
        "ends": ends,
        "spending": {**spending(store.list_purchases(ws_id), day), "possible_saving_usd": round(saving, 4),
                     "estimate": estimated_monthly(using)},
    }


@app.put("/api/today/marks")
def set_marks(
    req: CareMarkRequest,
    authorization: Optional[str] = Header(default=None),
    x_workspace_id: Optional[str] = Header(default=None),
) -> dict:
    store = _get_store()
    ws_id, _, _ = _resolve_workspace(authorization, x_workspace_id, store)
    _check_day(req.day, back_days=7)
    items = active_items(store.list_shelf_items(ws_id))
    in_period = [it["id"] for it in items if req.period in periods_for(it)]
    if req.item_id and req.item_id not in in_period:
        raise HTTPException(status_code=404, detail="Этого средства нет в этой части дня.")
    # "Mark all" covers the daily products; a twice-a-week mask is marked by hand.
    group = in_period if not req.done else required_ids(items, req.period) or in_period
    day = req.day.isoformat()
    store.set_care_marks(ws_id, day, req.period, [req.item_id] if req.item_id else group, req.done)
    if req.period != "any":
        marked = {m["item_id"] for m in store.list_care_marks(ws_id) if m["day"] == day and m["period"] == req.period}
        store.set_care_day(ws_id, day, req.period, period_complete(items, req.period, marked))
    return get_today(req.day, authorization, x_workspace_id)


@app.get("/api/analogs")
def get_analogs(
    product_id: Optional[str] = Query(default=None),
    shelf_item_id: Optional[str] = Query(default=None),
    authorization: Optional[str] = Header(default=None),
    x_workspace_id: Optional[str] = Header(default=None),
) -> dict:
    store = _get_store()
    ws_id, _, _ = _resolve_workspace(authorization, x_workspace_id, store)
    catalog = get_catalog()
    if shelf_item_id:
        reference = store.get_shelf_item(ws_id, shelf_item_id)
    else:
        product = catalog.by_id.get(product_id or "")
        reference = {**product.model_dump(), "id": None, "product_id": product.id} if product else None
    if not reference:
        raise HTTPException(status_code=404, detail="Средство не найдено.")
    comparable = bool(reference.get("price_usd") and reference.get("estimated_days_supply"))
    found = _find_analogs(reference, store, ws_id)
    return {
        "comparable": comparable,
        "ingredients_known": bool(reference.get("key_ingredients")),
        "analogs": [
            {
                **{key: getattr(a["product"], key) for key in (
                    "name", "domain", "category", "size_ml", "variant_label", "image_url", "store_name",
                    "product_url", "link_type", "price_usd", "estimated_days_supply")},
                "product_id": a["product"].id,
                **{key: value for key, value in a.items() if key != "product"},
            }
            for a in found
        ],
    }


@app.post("/api/purchases")
def add_purchase(
    req: PurchaseCreate,
    authorization: Optional[str] = Header(default=None),
    x_workspace_id: Optional[str] = Header(default=None),
) -> dict:
    """Record a purchase with the price really paid and put the product on the shelf."""
    store = _get_store()
    ws_id, user, _ = _resolve_workspace(authorization, x_workspace_id, store)
    _check_day(req.purchased_on, back_days=730)
    catalog = get_catalog()
    shelf = store.list_shelf_items(ws_id)
    item = next((it for it in shelf if it["id"] == req.shelf_item_id or (req.product_id and it["product_id"] == req.product_id)), None)
    product = catalog.by_id.get((item or {}).get("product_id") or req.product_id or "")
    if not item and not product:
        raise HTTPException(status_code=404, detail="Средство не найдено.")

    old = store.get_shelf_item(ws_id, req.replaces_item_id) if req.replaces_item_id else None
    supply = (item or {}).get("estimated_days_supply") or (product.estimated_days_supply if product else None)
    saved = purchase_saving(old, req.price_usd, supply) if old else 0.0
    if old:
        update_shelf_item(old["id"], ShelfItemUpdate(status="finished", in_active_routine=False), authorization, x_workspace_id)

    opened = req.purchased_on.isoformat() if req.opened else (item["opened_date"] if item and item["status"] == "using" else None)
    if product:
        create_shelf_item(
            ShelfItemCreate(
                product_id=product.id, status="using", price_usd=req.price_usd, opened_date=opened,
                pao_months=(item or {}).get("pao_months"), estimated_days_supply=supply, notes=(item or {}).get("notes") or "",
            ),
            authorization, x_workspace_id)
    else:
        store.upsert_shelf_item(ws_id, {**item, "status": "using", "in_active_routine": True,
                                        "price_usd": req.price_usd, "opened_date": opened})
    on_shelf = next(it for it in store.list_shelf_items(ws_id)
                    if (product and it["product_id"] == product.id) or (item and it["id"] == item["id"]))
    if old:  # what was marked today with the old product stays marked
        for m in store.list_care_marks(ws_id):
            if m["item_id"] == old["id"] and m["day"] == req.purchased_on.isoformat():
                store.set_care_marks(ws_id, m["day"], m["period"], [on_shelf["id"]], True)
    purchase = store.add_purchase(ws_id, {
        "shelf_item_id": on_shelf["id"],
        "product_id": on_shelf["product_id"],
        "name": on_shelf["name"],
        "domain": on_shelf["domain"],
        "category": on_shelf["category"],
        "store_name": product.store_name if product else "",
        "price_usd": req.price_usd,
        "saved_usd": saved,
        "purchased_on": req.purchased_on.isoformat(),
    })
    return {"purchase": purchase, "workspace": _build_workspace_payload(store, ws_id, account=user)}


@app.delete("/api/purchases/{purchase_id}")
def delete_purchase(
    purchase_id: str,
    authorization: Optional[str] = Header(default=None),
    x_workspace_id: Optional[str] = Header(default=None),
) -> dict:
    """Remove a spending record. The product stays on the shelf."""
    store = _get_store()
    ws_id, _, _ = _resolve_workspace(authorization, x_workspace_id, store)
    if not store.delete_purchase(ws_id, purchase_id):
        raise HTTPException(status_code=404, detail="Покупка не найдена.")
    return {"deleted": True}


# --- Weather, photo and barcode, ingredient list, prices, skin diary ---

@app.get("/api/weather")
def get_weather(
    authorization: Optional[str] = Header(default=None),
    x_workspace_id: Optional[str] = Header(default=None),
) -> dict:
    store = _get_store()
    ws_id, _, _ = _resolve_workspace(authorization, x_workspace_id, store)
    state = store.get_workspace_state(ws_id)
    city = state["city"]
    values = weather.load(city) if city in weather.CITIES else None
    owned = {it["category"] for it in state["shelf"] if it["status"] == "using"}
    return {"city": city, "city_label": weather.CITIES[city][0] if city in weather.CITIES else "",
            "values": values, "tips": weather.tips(values, owned) if values else []}


@app.post("/api/scan")
def scan_product(
    req: ScanRequest,
    authorization: Optional[str] = Header(default=None),
    x_workspace_id: Optional[str] = Header(default=None),
) -> dict:
    """Read the product name from a photo or a barcode. Nothing is added without the user."""
    _resolve_workspace(authorization, x_workspace_id, _get_store())
    try:
        return scan.scan(req.image, req.code)
    except scan.ScanError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/composition")
def explain_composition(
    req: CompositionRequest,
    authorization: Optional[str] = Header(default=None),
    x_workspace_id: Optional[str] = Header(default=None),
) -> dict:
    store = _get_store()
    ws_id, _, _ = _resolve_workspace(authorization, x_workspace_id, store)
    state = store.get_workspace_state(ws_id)
    allergies = [m["text"] for m in store.list_memories(ws_id) if m["kind"] == "allergy"]
    result = composition.explain(req.text, allergies, (state["profile"] or {}).get("avoidances", []))
    others = [it for it in state["shelf"] if it["status"] == "using" and it["id"] != req.shelf_item_id]
    item = store.get_shelf_item(ws_id, req.shelf_item_id) if req.shelf_item_id else None
    if req.shelf_item_id and not item:
        raise HTTPException(status_code=404, detail="Средство на полке не найдено.")
    if item and result["recognized"] and not item["product_id"]:
        # A product typed in by hand had no ingredients, so compatibility could not be checked.
        item = store.upsert_shelf_item(ws_id, {**item, "key_ingredients": result["ingredient_ids"], "ingredients_known": True})
        result["saved"] = True
    resolved, _ = get_catalog().resolve_owned_products(_shelf_to_owned_inputs(others), currency=state["currency"])
    this = RoutineItemRef(
        product_id="scanned", name=item["name"] if item else "Это средство", domain=item["domain"] if item else "skincare",
        category=item["category"] if item else "moisturizer", usage_time=item["usage_time"] if item else "",
        key_ingredients=result["ingredient_ids"], is_owned=True, ingredients_known=True)
    conflicts, _, _ = _get_agent().compatibility.evaluate_routine([this, *(owned_to_ref(o) for o in resolved)])
    result["alerts"] += [
        {"level": "danger" if c.severity == "high" else "warning", "text": f"{c.title}. {c.resolution or c.explanation}"}
        for c in conflicts if this.name in c.products
    ]
    return result


PRICE_LINKS = [
    ("Kaspi.kz", "https://kaspi.kz/shop/search/?text="),
    ("Золотое Яблоко", "https://goldapple.kz/catalogsearch/result?q="),
    ("Ozon", "https://ozon.kz/search/?text="),
    ("Wildberries", "https://www.wildberries.ru/catalog/0/search.aspx?search="),
    ("Mon Amie", "https://monamie.kz/catalog/?q="),
    ("MAKEUP", "https://makeup.kz/search/?q="),
]


def _price_subject(store: LocalStore, ws_id: str, product_id: Optional[str], shelf_item_id: Optional[str]):
    item = store.get_shelf_item(ws_id, shelf_item_id) if shelf_item_id else None
    product = get_catalog().by_id.get((item or {}).get("product_id") or product_id or "")
    if not item and not product:
        raise HTTPException(status_code=404, detail="Средство не найдено.")
    return product, item, product.id if product else item["id"]


def _price_table(store: LocalStore, ws_id: str, product, item, key: str) -> dict:
    """Catalog price, prices the user saw and the last purchase. Stores are not read automatically."""
    name = product.name if product else item["name"]
    rows = [{"source": "note", **n} for n in store.list_price_notes(ws_id, key)]
    if product:
        rows.append({"source": "catalog", "id": None, "store": product.store_name, "price_usd": product.price_usd, "seen_on": None,
                     "url": product.product_url})
    bought = next((p for p in store.list_purchases(ws_id)
                   if (product and p["product_id"] == product.id) or (item and p["shelf_item_id"] == item["id"])), None)
    if bought:
        rows.append({"source": "purchase", "id": None, "store": bought["store_name"], "price_usd": bought["price_usd"], "seen_on": bought["purchased_on"]})
    rows.sort(key=lambda r: r["price_usd"])
    return {"name": name, "rows": rows, "links": [{"store": label, "url": url + quote(name)} for label, url in PRICE_LINKS]}


@app.get("/api/prices")
def get_prices(
    product_id: Optional[str] = Query(default=None),
    shelf_item_id: Optional[str] = Query(default=None),
    authorization: Optional[str] = Header(default=None),
    x_workspace_id: Optional[str] = Header(default=None),
) -> dict:
    store = _get_store()
    ws_id, _, _ = _resolve_workspace(authorization, x_workspace_id, store)
    return _price_table(store, ws_id, *_price_subject(store, ws_id, product_id, shelf_item_id))


@app.post("/api/prices")
def add_price(
    req: PriceNoteCreate,
    authorization: Optional[str] = Header(default=None),
    x_workspace_id: Optional[str] = Header(default=None),
) -> dict:
    store = _get_store()
    ws_id, _, _ = _resolve_workspace(authorization, x_workspace_id, store)
    _check_day(req.seen_on, back_days=365)
    product, item, key = _price_subject(store, ws_id, req.product_id, req.shelf_item_id)
    store.save_price_note(ws_id, key, " ".join(req.store.split()), req.price_usd, req.seen_on.isoformat())
    return _price_table(store, ws_id, product, item, key)


@app.delete("/api/prices/{note_id}")
def delete_price(
    note_id: str,
    authorization: Optional[str] = Header(default=None),
    x_workspace_id: Optional[str] = Header(default=None),
) -> dict:
    store = _get_store()
    ws_id, _, _ = _resolve_workspace(authorization, x_workspace_id, store)
    if not store.delete_price_note(ws_id, note_id):
        raise HTTPException(status_code=404, detail="Цена не найдена.")
    return {"deleted": True}


@app.get("/api/diary")
def get_diary(
    authorization: Optional[str] = Header(default=None),
    x_workspace_id: Optional[str] = Header(default=None),
) -> dict:
    """Entries with the products opened shortly before them, which helps to notice a connection."""
    store = _get_store()
    ws_id, _, _ = _resolve_workspace(authorization, x_workspace_id, store)
    opened = [(it, parse_day(it["opened_date"])) for it in store.list_shelf_items(ws_id)]
    entries = store.list_diary(ws_id)
    for entry in entries:
        day = date.fromisoformat(entry["day"])
        entry["new_products"] = [
            it["name"] for it, start in opened
            if start and it["domain"] in ("skincare", "makeup", "grooming") and 0 <= (day - start).days <= 14
        ]
    return {"entries": entries}


@app.post("/api/diary")
def add_diary_entry(
    req: DiaryEntryCreate,
    authorization: Optional[str] = Header(default=None),
    x_workspace_id: Optional[str] = Header(default=None),
) -> dict:
    store = _get_store()
    ws_id, _, _ = _resolve_workspace(authorization, x_workspace_id, store)
    _check_day(req.day, back_days=365)
    store.add_diary_entry(ws_id, {**req.model_dump(), "day": req.day.isoformat(), "note": req.note.strip()})
    return get_diary(authorization, x_workspace_id)


@app.get("/api/diary/{entry_id}/photo")
def get_diary_photo(
    entry_id: str,
    authorization: Optional[str] = Header(default=None),
    x_workspace_id: Optional[str] = Header(default=None),
) -> dict:
    store = _get_store()
    ws_id, _, _ = _resolve_workspace(authorization, x_workspace_id, store)
    photo = store.get_diary_photo(ws_id, entry_id)
    if not photo:
        raise HTTPException(status_code=404, detail="Фото не найдено.")
    return {"photo": photo}


@app.delete("/api/diary/{entry_id}")
def delete_diary_entry(
    entry_id: str,
    authorization: Optional[str] = Header(default=None),
    x_workspace_id: Optional[str] = Header(default=None),
) -> dict:
    store = _get_store()
    ws_id, _, _ = _resolve_workspace(authorization, x_workspace_id, store)
    if not store.delete_diary_entry(ws_id, entry_id):
        raise HTTPException(status_code=404, detail="Запись не найдена.")
    return get_diary(authorization, x_workspace_id)


# --- Memory ---

def _rebuild_after_memory(store: LocalStore, ws_id: str) -> None:
    """Drop pins that became unsafe and rebuild the plan."""
    state = store.get_workspace_state(ws_id)
    blocked = blocked_ids(get_catalog(), store.list_memories(ws_id))
    pins = {slot: pid for slot, pid in state["pinned_slots"].items() if pid not in blocked}
    store.set_pinned_slots(ws_id, pins)
    _rebuild_plan(store, ws_id)


def _rebuild_plan(store: LocalStore, ws_id: str) -> None:
    """Build the saved plan again after a setting changed."""
    state = store.get_workspace_state(ws_id)
    if not state["profile"] or not state["routine"]:
        return
    old = RoutineResponse(**state["routine"])
    profile = _enrich_profile_with_workspace(UserProfile(**state["profile"]), store, ws_id, merge_shelf=True)
    routine = _get_agent().build_routine(
        profile, previous_steps=old.steps, previous_budget_usd=old.budget_usd, force_fast_local=True)
    routine.budget_diff = []  # it explains a new budget, and the budget did not change here
    store.save_routine(ws_id, routine.model_dump())


@app.post("/api/memories")
def add_memory(
    req: MemoryCreate,
    authorization: Optional[str] = Header(default=None),
    x_workspace_id: Optional[str] = Header(default=None),
) -> dict:
    store = _get_store()
    ws_id, user, _ = _resolve_workspace(authorization, x_workspace_id, store)
    try:
        store.add_memory(ws_id, req.kind, req.text)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    _rebuild_after_memory(store, ws_id)
    return _build_workspace_payload(store, ws_id, account=user)


@app.delete("/api/memories/{memory_id}")
def delete_memory(
    memory_id: str,
    authorization: Optional[str] = Header(default=None),
    x_workspace_id: Optional[str] = Header(default=None),
) -> dict:
    store = _get_store()
    ws_id, user, _ = _resolve_workspace(authorization, x_workspace_id, store)
    if not store.delete_memory(ws_id, memory_id):
        raise HTTPException(status_code=404, detail="Запись не найдена.")
    _rebuild_after_memory(store, ws_id)
    return _build_workspace_payload(store, ws_id, account=user)


# --- Routine Generation, Rebalance, Replace & Pin ---

@app.post("/api/routine/generate", response_model=RoutineResponse)
def generate_routine(
    profile: UserProfile,
    authorization: Optional[str] = Header(default=None),
    x_workspace_id: Optional[str] = Header(default=None),
) -> RoutineResponse:
    store = _get_store()
    ws_id, user, use_workspace = _resolve_workspace(authorization, x_workspace_id, store, stateless=True)
    agent = _get_agent()

    # Save profile & merge persisted shelf/pins/dislikes when workspace header or auth session is used
    effective_profile = (
        _enrich_profile_with_workspace(profile, store, ws_id, merge_shelf=True)
        if use_workspace
        else profile
    )
    response = agent.build_routine(effective_profile)

    if use_workspace:
        store.save_profile(ws_id, profile.model_dump())
        if user:  # one answer in the questionnaire and in the account
            store.update_user_gender_profile(user["id"], profile.gender if profile.gender in ("male", "female") else "individual")
        store.save_routine(ws_id, response.model_dump())
    return response


@app.post("/api/routine/rebalance", response_model=RoutineResponse)
def rebalance_routine(
    req: RebalanceRequest,
    authorization: Optional[str] = Header(default=None),
    x_workspace_id: Optional[str] = Header(default=None),
) -> RoutineResponse:
    store = _get_store()
    ws_id, _, use_workspace = _resolve_workspace(authorization, x_workspace_id, store, stateless=True)
    agent = _get_agent()

    old_budget = req.profile.budget_usd
    updated_profile = req.profile.model_copy(update={"budget_usd": req.new_budget_usd})
    effective_profile = (
        _enrich_profile_with_workspace(updated_profile, store, ws_id, merge_shelf=True)
        if use_workspace
        else updated_profile
    )

    response = agent.build_routine(
        profile=effective_profile,
        previous_steps=req.previous_steps,
        previous_budget_usd=old_budget,
        force_fast_local=True,
    )
    if use_workspace:
        store.save_profile(ws_id, updated_profile.model_dump())
        store.save_routine(ws_id, response.model_dump())
    return response


@app.get("/api/routine/alternatives")
def get_alternatives(
    slot: str = Query(...),
    current_product_id: Optional[str] = Query(default=None),
    authorization: Optional[str] = Header(default=None),
    x_workspace_id: Optional[str] = Header(default=None),
) -> dict:
    store = _get_store()
    ws_id, _, _ = _resolve_workspace(authorization, x_workspace_id, store)
    catalog = get_catalog()
    agent = _get_agent()
    state = store.get_workspace_state(ws_id)

    profile = UserProfile(**state["profile"]) if state["profile"] else UserProfile(currency=state["currency"])
    profile = _enrich_profile_with_workspace(profile, store, ws_id, merge_shelf=True)
    resolved_owned, _ = catalog.resolve_owned_products(profile.owned_products, currency=profile.currency)
    current_steps = RoutineResponse(**state["routine"]).steps if state["routine"] else []

    alts = agent.optimizer.get_slot_alternatives(
        slot=slot,
        profile=profile,
        owned_products=resolved_owned,
        current_product_id=current_product_id,
        other_steps=current_steps,
        limit=6,
    )
    return {
        "slot": slot,
        "slot_label": SLOT_METADATA.get(slot, {}).get("label", slot),
        "currency": profile.currency,
        "alternatives": alts,
    }


@app.post("/api/routine/replace-step", response_model=RoutineResponse)
def replace_single_step(
    req: ReplaceStepRequest,
    authorization: Optional[str] = Header(default=None),
    x_workspace_id: Optional[str] = Header(default=None),
) -> RoutineResponse:
    store = _get_store()
    ws_id, _, _ = _resolve_workspace(authorization, x_workspace_id, store)
    catalog = get_catalog()
    agent = _get_agent()
    state = store.get_workspace_state(ws_id)

    if not state["routine"] or not state["profile"]:
        raise HTTPException(status_code=400, detail="Сначала создайте рутину.")

    new_prod = catalog.by_id.get(req.new_product_id)
    if not new_prod:
        raise HTTPException(status_code=404, detail="Выбранное средство не найдено в каталоге.")
    if new_prod.category != req.slot:
        raise HTTPException(status_code=400, detail="Выбранное средство относится к другой категории.")

    profile = _enrich_profile_with_workspace(UserProfile(**state["profile"]), store, ws_id, merge_shelf=True)
    routine = RoutineResponse(**state["routine"])
    prev_steps = [s.model_copy() for s in routine.steps]
    currency = profile.currency

    # Score candidate to get clear match_reasons & data_limitations
    resolved_owned, _ = catalog.resolve_owned_products(profile.owned_products, currency=currency)
    cands = agent.retriever.retrieve(
        profile=profile,
        owned_products=resolved_owned,
        domain=new_prod.domain,
        category=req.slot,
        exclude_ids=set(),
        top_k=30,
    )
    matched_cand = next((c for c in cands if c.product.id == new_prod.id), None)
    monthly = round(new_prod.price_usd * 30.0 / max(1, new_prod.estimated_days_supply), 2)
    meta = SLOT_METADATA[req.slot]

    new_step = RoutineStep(
        slot=req.slot,
        slot_label=meta["label"],
        domain=meta["domain"],
        domain_label=DOMAIN_LABELS_RU[meta["domain"]],
        is_core=meta["is_core"],
        status="recommended",
        product_id=new_prod.id,
        name=new_prod.name,
        brand=new_prod.brand,
        price_usd=round(new_prod.price_usd, 2),
        effective_cost_usd=round(new_prod.price_usd, 2),
        display_price=format_amount_from_usd(new_prod.price_usd, currency),
        price_source=price_source_label(currency),
        usage_time=localize_usage_time(new_prod.usage_time),
        key_ingredients=list(new_prod.key_ingredients),
        ingredients_known=True,
        compatibility_verified=True,
        requires_shade_match=new_prod.requires_shade_match,
        is_pinned=req.pin_after_replace,
        match_score=matched_cand.match_score if matched_cand else 80.0,
        match_reasons=(["Выбрано вами при замене"] + (matched_cand.match_reasons[:3] if matched_cand else [])),
        data_limitations=matched_cand.data_limitations if matched_cand else [],
        rationale=agent.optimizer._build_rationale_ru(matched_cand) if matched_cand else new_prod.description,
        description=new_prod.description,
        size_ml=new_prod.size_ml,
        variant_label=new_prod.variant_label,
        gender_focus=new_prod.gender_focus,
        image_url=new_prod.image_url,
        image_source=new_prod.image_source,
        store_name=new_prod.store_name,
        product_url=new_prod.product_url,
        link_type=new_prod.link_type,
        estimated_days_supply=new_prod.estimated_days_supply,
        monthly_cost_usd=monthly,
        display_monthly_cost=format_amount_from_usd(monthly, currency),
    )

    replaced = False
    for idx, st in enumerate(routine.steps):
        if st.slot == req.slot and "(доп." not in st.slot_label:
            routine.steps[idx] = new_step
            replaced = True
            break
    if not replaced:
        routine.steps.append(new_step)
        routine.steps.sort(key=lambda s: SLOT_METADATA.get(s.slot, {"order": 99})["order"])

    if round(sum(step.effective_cost_usd for step in routine.steps), 2) > profile.budget_usd:
        raise HTTPException(status_code=400, detail="Замена превышает бюджет. Выберите более доступный вариант.")
    pins = dict(state["pinned_slots"])
    if req.pin_after_replace:
        pins[req.slot] = new_prod.id
        store.set_pinned_slots(ws_id, pins)

    routine = _recalculate_routine_from_steps(routine, profile, catalog, agent, pins)
    routine.budget_diff = compute_budget_diff(prev_steps, routine.steps, profile.budget_usd, profile.budget_usd, currency)
    store.save_routine(ws_id, routine.model_dump())
    return routine


@app.post("/api/routine/pin")
def toggle_pin(
    req: PinStepRequest,
    authorization: Optional[str] = Header(default=None),
    x_workspace_id: Optional[str] = Header(default=None),
) -> dict:
    store = _get_store()
    ws_id, _, _ = _resolve_workspace(authorization, x_workspace_id, store)
    pins = store.get_pinned_slots(ws_id)
    if req.pinned and req.product_id:
        pins[req.slot] = req.product_id
    else:
        pins.pop(req.slot, None)
    store.set_pinned_slots(ws_id, pins)

    state = store.get_workspace_state(ws_id)
    if state["routine"]:
        rout = RoutineResponse(**state["routine"])
        for s in rout.steps:
            s.is_pinned = pins.get(s.slot) == s.product_id
        store.save_routine(ws_id, rout.model_dump())
        state["routine"] = rout.model_dump()
    return {"pinned_slots": pins, "routine": state["routine"]}


# --- Contextual AI Assistant ---

@app.get("/api/chat")
def get_chat(
    authorization: Optional[str] = Header(default=None),
    x_workspace_id: Optional[str] = Header(default=None),
) -> dict:
    store = _get_store()
    ws_id, _, _ = _resolve_workspace(authorization, x_workspace_id, store)
    llm_cfg = settings.resolve_chat_llm()
    return {
        "llm_configured": llm_cfg["configured"],
        "llm_provider": llm_cfg["provider"],
        "llm_model": llm_cfg["model"],
        "messages": store.list_chat_messages(ws_id),
    }


@app.post("/api/chat")
def send_chat(
    req: ChatRequest,
    authorization: Optional[str] = Header(default=None),
    x_workspace_id: Optional[str] = Header(default=None),
    x_language: Optional[str] = Header(default=None),
) -> dict:
    ctx = _chat_context(req, authorization, x_workspace_id, x_language)
    store, ws_id, assistant, cfg, args = ctx
    reply = (personal_reply(assistant, args, cfg, store, ws_id, metadata) or catalog_reply(assistant, args)
             or assistant.respond(**args))
    return _save_chat(store, ws_id, cfg, args["user_text"], reply)


def _chat_context(req, authorization, x_workspace_id, x_language=None):
    store = _get_store()
    ws_id, user, _ = _resolve_workspace(authorization, x_workspace_id, store)
    assistant = _get_assistant()
    llm_cfg = settings.resolve_chat_llm()

    state = store.get_workspace_state(ws_id)
    history = state["chat"]
    currency: CurrencyCode = state["currency"]
    default_gender = (
        GENDER_PROFILE_TO_USER_GENDER.get(user["gender_profile"], "unspecified")
        if user
        else "unspecified"
    )
    profile = (
        _enrich_profile_with_workspace(UserProfile(**state["profile"]), store, ws_id, merge_shelf=True)
        if state["profile"]
        else None
    )
    routine = RoutineResponse(**state["routine"]) if state["routine"] else None

    return store, ws_id, assistant, llm_cfg, dict(
        user_text=req.message.strip(), history=history, profile=profile, routine=routine,
        shelf=state["shelf"], currency=currency, default_gender=default_gender,
        memories=store.list_memories(ws_id),
        # Only replies written by a model depend on it. Ready texts are translated in the browser.
        language=x_language if x_language in REPLY_LANGUAGE else "ru",
    )


def _save_chat(store, ws_id, llm_cfg, text, reply):
    user_msg = store.add_chat_message(ws_id, role="user", content=text, ai_source="user")
    ids = reply.get("product_ids")
    if ids is None:
        ids = [p.id for p in named(get_catalog(), reply["content"])]
    assistant_msg = store.add_chat_message(
        ws_id, product_ids=ids,
        role="assistant",
        content=reply["content"],
        ai_source=reply["ai_source"],
        proposal=reply["proposal"],
        proposal_status="pending" if reply["proposal"] else None,
    )
    return {
        "user_message": user_msg,
        "assistant_message": assistant_msg,
        "llm_configured": llm_cfg["configured"],
        "llm_provider": llm_cfg["provider"],
        "llm_model": reply.get("model_used") or llm_cfg["model"],
    }


@app.post("/api/chat/stream")
def stream_chat(req: ChatRequest, authorization: Optional[str] = Header(default=None),
                x_workspace_id: Optional[str] = Header(default=None),
                x_language: Optional[str] = Header(default=None)):
    store, ws_id, assistant, cfg, args = _chat_context(req, authorization, x_workspace_id, x_language)

    async def events():
        try:
            exact = assistant.exact_answer(args["user_text"], args["routine"], args["currency"])
            reply = await run_in_threadpool(personal_reply, assistant, args, cfg, store, ws_id, metadata)
            if reply is None:
                reply = await run_in_threadpool(catalog_reply, assistant, args)
            if reply is not None:
                result = await run_in_threadpool(_save_chat, store, ws_id, cfg, args["user_text"], reply)
                yield json.dumps({"done": result}) + "\n"
                return
            if (
                cfg["configured"] and cfg["provider"] == "ollama"
                and not exact and not assistant.wants_perfume_advice(args["user_text"])
            ):
                local, proposal = await run_in_threadpool(
                    assistant._build_local_reply_and_proposal,
                    **{k: v for k, v in args.items() if k not in ("history", "language")})
                profile = args["profile"]
                if proposal and profile and proposal.projected_spend_usd is not None:
                    limit = next((a.new_budget_usd for a in proposal.actions
                                  if a.new_budget_usd is not None), profile.budget_usd)
                    if proposal.projected_spend_usd > limit + 1e-6:
                        proposal = None
                        local = "Вариант превышает бюджет. Попробуйте пересобрать набор."
                messages = assistant.chat_messages(args["user_text"], args["history"], profile,
                                                   args["routine"], args["shelf"], proposal, args["memories"], args["language"])
                body = dict(model=cfg["model"], messages=messages, stream=True, keep_alive="15m",
                            options={"temperature": 0.3, "num_predict": 96})
                url = cfg["base_url"].rstrip("/").removesuffix("/v1") + "/api/chat"
                advice = pending = ""
                async with httpx.AsyncClient(timeout=cfg.get("timeout", 90)) as client:
                    async with client.stream("POST", url, json=body) as response:
                        response.raise_for_status()
                        async for line in response.aiter_lines():
                            if not line:
                                continue
                            part = json.loads(line)
                            pending += part["message"]["content"]
                            # Only complete advice sentences may reach the UI. Keep commerce in the card.
                            if pending.rstrip().endswith((".", "!", "?")):
                                if assistant.keep_sentence(pending, args["language"]):
                                    advice += pending
                                    yield json.dumps({"delta": pending}) + "\n"
                                pending = ""
                            if part["done"]:
                                break
                        else:
                            raise ValueError("Incomplete response")
                reply = dict(content=advice.strip() or local, proposal=proposal.model_dump() if proposal else None,
                             ai_source="llm_ollama" if advice else "local_catalog_helper")
            else:
                reply = await run_in_threadpool(assistant.respond, **args)
                # When the cloud model is down or out of quota, the local answer is already in the reply.
            result = await run_in_threadpool(_save_chat, store, ws_id, cfg, args["user_text"], reply)
            yield json.dumps({"done": result}) + "\n"
        except (ValueError, KeyError, TypeError, httpx.HTTPError):
            yield json.dumps({"error": True}) + "\n"

    return StreamingResponse(events(), media_type="application/x-ndjson",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


@app.post("/api/chat/apply")
def apply_chat_proposal(
    req: ChatApplyRequest,
    authorization: Optional[str] = Header(default=None),
    x_workspace_id: Optional[str] = Header(default=None),
) -> dict:
    store = _get_store()
    ws_id, user, _ = _resolve_workspace(authorization, x_workspace_id, store)
    catalog = get_catalog()
    agent = _get_agent()

    with store.apply_transaction():
        return _apply_confirmed(req, store, ws_id, user, catalog, agent, authorization)


def _apply_confirmed(req, store, ws_id, user, catalog, agent, authorization):
    msg = store.get_chat_message(ws_id, req.message_id)
    if not msg or not msg.get("proposal"):
        raise HTTPException(status_code=404, detail="Предложение изменений не найдено.")

    if msg.get("proposal_status") != "pending":
        return {"message": msg, "workspace": _build_workspace_payload(store, ws_id, account=user)}

    if req.decision == "reject":
        updated_msg = store.update_chat_proposal_status(ws_id, req.message_id, "rejected")
        return {"message": updated_msg, "workspace": _build_workspace_payload(store, ws_id, account=user)}

    state = store.get_workspace_state(ws_id)
    actions = msg["proposal"].get("actions", [])
    has_build_routine = any(a.get("action_type") == "build_routine" for a in actions)

    remembered = [a for a in actions if a.get("action_type") == "remember"]
    for act in remembered:
        store.add_memory(ws_id, act["memory_kind"], act["memory_text"])
    personal = {"rename", "update_profile", "add_wishlist", "add_shelf", "navigate", "remember"}
    for action in actions:
        kind = action["action_type"]
        if kind == "rename":
            store.update_identity(ws_id, display_name=action["profile_patch"]["display_name"])
            if user:
                user = store.get_user_by_workspace(ws_id)
        elif kind == "update_profile":
            base = state["profile"] or {"currency": state["currency"], "gender": (
                GENDER_PROFILE_TO_USER_GENDER.get(user["gender_profile"], "unspecified") if user else "unspecified")}
            updated = UserProfile(**{**base, **action["profile_patch"]})
            if any(a["action_type"] == "rename" for a in actions):
                updated.display_name = store.get_workspace_state(ws_id)["display_name"]
            store.save_profile(ws_id, updated.model_dump())
    state = store.get_workspace_state(ws_id)
    additions = [a for a in actions if a["action_type"] in ("add_shelf", "add_wishlist")]
    if additions:
        current = UserProfile(**(state["profile"] or {}))
        excluded = blocked_ids(catalog, store.list_memories(ws_id)) | set(current.disliked_product_ids)
        allowed = {p.id for p in safe_choices(catalog, current, excluded)}
        existing = {i["product_id"]: i for i in state["shelf"]}
        for act in additions:
            pid = act["product_id"]
            previous = existing.get(pid, {})
            status = "wishlist" if act["action_type"] == "add_wishlist" else "using"
            if pid not in allowed or previous.get("status") == "disliked":
                raise HTTPException(409, "Ограничения изменились. Запросите новую подборку.")
            if previous.get("status") == "using" and status == "wishlist":
                raise HTTPException(409, "Товар уже используется. Его статус на полке сохранён.")
            if previous.get("status") == status:
                continue
            p = catalog.by_id[pid]
            store.upsert_shelf_item(ws_id, {
                "product_id": pid, "name": p.name, "brand": p.brand, "category": p.category, "domain": p.domain,
                "price_usd": p.price_usd, "estimated_days_supply": p.estimated_days_supply,
                "ingredients_known": True, "key_ingredients": list(p.key_ingredients),
                "usage_time": localize_usage_time(p.usage_time), **previous,
                "status": status, "in_active_routine": status == "using",
            })
    if all(a["action_type"] in personal for a in actions):
        if remembered or any(a["action_type"] in ("update_profile", "add_shelf") for a in actions):
            _rebuild_after_memory(store, ws_id)
        updated_msg = store.update_chat_proposal_status(ws_id, req.message_id, "applied")
        return {"message": updated_msg, "workspace": _build_workspace_payload(store, ws_id, account=user)}

    if not state["profile"] and not has_build_routine:
        raise HTTPException(status_code=400, detail="Профиль не найден.")

    profile = (
        UserProfile(**state["profile"])
        if state["profile"]
        else UserProfile(
            display_name=(user["display_name"] if user else state.get("display_name", "")),
            gender=GENDER_PROFILE_TO_USER_GENDER.get(user["gender_profile"], "unspecified") if user else "unspecified",
            currency=state["currency"],
        )
    )
    routine = RoutineResponse(**state["routine"]) if state["routine"] else None
    pins = dict(state["pinned_slots"])

    needs_full_rebuild = False
    is_full_build = False
    single_slot_replacements: list[tuple[str, str]] = []

    for act in actions:
        atype = act.get("action_type")
        if atype == "build_routine" and isinstance(act.get("profile_patch"), dict):
            merged_prof = {**profile.model_dump(), **act["profile_patch"], "currency": state["currency"]}
            merged_prof["display_name"] = state["display_name"]
            profile = UserProfile(**merged_prof)
            needs_full_rebuild = True
            is_full_build = True
        elif atype == "update_budget" and act.get("new_budget_usd") is not None:
            profile = profile.model_copy(update={"budget_usd": float(act["new_budget_usd"])})
            needs_full_rebuild = True
        elif atype == "set_complexity" and act.get("new_complexity"):
            profile = profile.model_copy(update={"routine_complexity": act["new_complexity"]})
            needs_full_rebuild = True
        elif atype == "mark_owned" and act.get("product_id"):
            pid = act["product_id"]
            p = catalog.by_id.get(pid)
            if p:
                store.upsert_shelf_item(
                    ws_id,
                    {
                        "product_id": p.id,
                        "name": p.name,
                        "brand": p.brand,
                        "domain": p.domain,
                        "category": p.category,
                        "status": "using",
                        "in_active_routine": True,
                        "price_usd": p.price_usd,
                        "estimated_days_supply": p.estimated_days_supply,
                        "ingredients_known": True,
                        "key_ingredients": list(p.key_ingredients),
                        "usage_time": localize_usage_time(p.usage_time),
                        "notes": "Отмечено как имеющееся через ассистента.",
                    },
                )
            needs_full_rebuild = True
        elif atype == "mark_disliked" and act.get("product_id"):
            pid = act["product_id"]
            p = catalog.by_id.get(pid)
            if p:
                store.upsert_shelf_item(
                    ws_id,
                    {
                        "product_id": p.id,
                        "name": p.name,
                        "brand": p.brand,
                        "domain": p.domain,
                        "category": p.category,
                        "status": "disliked",
                        "in_active_routine": False,
                        "price_usd": p.price_usd,
                        "ingredients_known": True,
                        "key_ingredients": list(p.key_ingredients),
                        "notes": "Отмечено как «Не подошёл» через ассистента.",
                    },
                )
            if act.get("slot") and pins.get(act["slot"]) == pid:
                pins.pop(act["slot"], None)
                store.set_pinned_slots(ws_id, pins)
            needs_full_rebuild = True
        elif atype == "replace_slot" and act.get("slot") and act.get("product_id") and not is_full_build:
            single_slot_replacements.append((act["slot"], act["product_id"]))

    store.save_profile(ws_id, profile.model_dump())

    # Apply targeted single-slot replacements cleanly without disturbing the rest of the routine
    if single_slot_replacements and not needs_full_rebuild and routine is not None:
        for slot, pid in single_slot_replacements:
            replace_single_step(
                ReplaceStepRequest(slot=slot, new_product_id=pid, pin_after_replace=True),
                authorization=authorization,
                x_workspace_id=ws_id,
            )
    else:
        if not is_full_build:
            for slot, pid in single_slot_replacements:
                pins[slot] = pid
            store.set_pinned_slots(ws_id, pins)
        enriched = _enrich_profile_with_workspace(profile, store, ws_id, merge_shelf=True)
        prev_steps = routine.steps if routine else None
        prev_budget = routine.budget_usd if routine else profile.budget_usd
        new_rout = agent.build_routine(
            enriched,
            previous_steps=prev_steps,
            previous_budget_usd=prev_budget,
            force_fast_local=True,
        )
        store.save_routine(ws_id, new_rout.model_dump())

    updated_msg = store.update_chat_proposal_status(ws_id, req.message_id, "applied")
    return {"message": updated_msg, "workspace": _build_workspace_payload(store, ws_id, account=user)}


@app.delete("/api/chat")
def clear_chat(
    authorization: Optional[str] = Header(default=None),
    x_workspace_id: Optional[str] = Header(default=None),
) -> dict:
    store = _get_store()
    ws_id, _, _ = _resolve_workspace(authorization, x_workspace_id, store)
    store.clear_chat(ws_id)
    return {"cleared": True}


# --- Feedback & Jira Cloud Integration ---

def _jira_meta() -> dict[str, Any]:
    base = settings.jira_base_url.strip().rstrip("/")
    key = settings.jira_project_key.strip().upper()
    return {
        "jira_configured": settings.jira_configured,
        "jira_project_key": key,
        "jira_board_url": f"{base}/jira/software/projects/{key}/boards" if settings.jira_configured else "",
    }


@app.get("/api/feedback")
def list_feedback(
    authorization: Optional[str] = Header(default=None),
    x_workspace_id: Optional[str] = Header(default=None),
) -> dict:
    store = _get_store()
    ws_id, _, _ = _resolve_workspace(authorization, x_workspace_id, store)
    return {
        **_jira_meta(),
        "issues": store.list_feedback_issues(ws_id),
    }


@app.post("/api/feedback")
def create_feedback(
    payload: FeedbackCreate,
    authorization: Optional[str] = Header(default=None),
    x_workspace_id: Optional[str] = Header(default=None),
) -> dict:
    store = _get_store()
    ws_id, _, _ = _resolve_workspace(authorization, x_workspace_id, store)
    summary = payload.summary.strip()
    if len(summary) < 3:
        raise HTTPException(status_code=400, detail="Напишите короткий заголовок (от 3 символов).")

    issue = store.create_feedback_issue(ws_id, payload.model_dump())
    if settings.jira_configured:
        try:
            synced = jira.create_issue(
                summary=issue["summary"],
                description=issue["description"],
                category=issue["category"],
                product_id=issue["product_id"],
                product_name=issue["product_name"],
                page_view=issue["page_view"],
            )
            issue = store.update_feedback_sync(
                ws_id,
                issue["id"],
                jira_key=synced["issue_key"],
                jira_url=synced["issue_url"],
                sync_status="synced",
            ) or issue
        except jira.JiraError as exc:
            issue = store.update_feedback_sync(
                ws_id,
                issue["id"],
                jira_key=None,
                jira_url=None,
                sync_status="failed",
                sync_error=str(exc),
            ) or issue
    return {**_jira_meta(), "issue": issue}


@app.post("/api/feedback/{issue_id}/sync")
def sync_feedback_to_jira(
    issue_id: str,
    authorization: Optional[str] = Header(default=None),
    x_workspace_id: Optional[str] = Header(default=None),
) -> dict:
    store = _get_store()
    ws_id, _, _ = _resolve_workspace(authorization, x_workspace_id, store)
    issue = store.get_feedback_issue(ws_id, issue_id)
    if not issue:
        raise HTTPException(status_code=404, detail="Обращение не найдено.")
    if issue["sync_status"] == "synced" and issue["jira_key"]:
        return {**_jira_meta(), "issue": issue}
    if not settings.jira_configured:
        raise HTTPException(status_code=400, detail="Jira не настроена. Укажите JIRA_BASE_URL, JIRA_EMAIL и JIRA_API_TOKEN в .env.")
    try:
        synced = jira.create_issue(
            summary=issue["summary"],
            description=issue["description"],
            category=issue["category"],
            product_id=issue["product_id"],
            product_name=issue["product_name"],
            page_view=issue["page_view"],
        )
        updated = store.update_feedback_sync(
            ws_id,
            issue["id"],
            jira_key=synced["issue_key"],
            jira_url=synced["issue_url"],
            sync_status="synced",
        )
        return {**_jira_meta(), "issue": updated or issue}
    except jira.JiraError as exc:
        updated = store.update_feedback_sync(
            ws_id,
            issue["id"],
            jira_key=None,
            jira_url=None,
            sync_status="failed",
            sync_error=str(exc),
        )
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.delete("/api/feedback/{issue_id}")
def delete_feedback(
    issue_id: str,
    authorization: Optional[str] = Header(default=None),
    x_workspace_id: Optional[str] = Header(default=None),
) -> dict:
    store = _get_store()
    ws_id, _, _ = _resolve_workspace(authorization, x_workspace_id, store)
    if not store.delete_feedback_issue(ws_id, issue_id):
        raise HTTPException(status_code=404, detail="Обращение не найдено.")
    return {"deleted": True}


@app.get("/api/jira/board")
def get_jira_board(
    authorization: Optional[str] = Header(default=None),
    x_workspace_id: Optional[str] = Header(default=None),
) -> dict:
    store = _get_store()
    _resolve_workspace(authorization, x_workspace_id, store)
    meta = _jira_meta()
    if settings.jira_configured:
        try:
            issues = jira.list_project_issues(max_results=30)
            return {**meta, "source": "jira_live", "issues": issues, "error": ""}
        except jira.JiraError as exc:
            return {**meta, "source": "local_backlog", "issues": jira.load_local_backlog(), "error": str(exc)}
    return {**meta, "source": "local_backlog", "issues": jira.load_local_backlog(), "error": ""}


class RevalidatedStaticFiles(StaticFiles):
    """Serve assets with ETag revalidation so browsers never keep an outdated interface."""

    def file_response(self, *args, **kwargs):
        response = super().file_response(*args, **kwargs)
        response.headers["Cache-Control"] = "no-cache"
        return response


if FRONTEND_DIR.exists():
    app.mount("/static", RevalidatedStaticFiles(directory=str(FRONTEND_DIR)), name="static")

    @app.get("/", include_in_schema=False)
    @app.get("/u/{token}", include_in_schema=False)
    def serve_index(token: str = "") -> FileResponse:
        return FileResponse(str(FRONTEND_DIR / "index.html"), headers={"Cache-Control": "no-cache"})
