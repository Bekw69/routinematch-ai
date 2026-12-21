"""Pydantic schemas for RoutineMatch AI (7 categories, grooming, product cards, identity, shelf, and chat)."""

from __future__ import annotations

import base64
import binascii
import re
from datetime import date
from typing import Annotated, Any, Literal, Optional

from pydantic import AfterValidator, BaseModel, Field, model_validator

from app.currency import CurrencyCode


DomainType = Literal["skincare", "haircare", "bodycare", "hands_lips", "grooming", "fragrance", "makeup", "oral", "nails"]
AIModeOption = Literal["auto", "local", "llm"]
RoutineComplexity = Literal["minimal", "standard", "extended"]
# How price counts when two products suit about equally well. The budget is only a limit.
PriceTier = Literal["economy", "balanced", "premium"]
# Skin tone from a selfie (by the ITA angle of skin colour) and the answer about sunburn.
SkinTone = Literal["very_light", "light", "intermediate", "tan", "brown", "dark"]
SunReaction = Literal["burns", "burns_then_tans", "rarely_burns"]
ShelfStatus = Literal["using", "wishlist", "finished", "disliked"]
GenderOption = Literal["unspecified", "female", "male", "other"]
AccountGenderProfile = Literal["male", "female", "individual"]
ShavingHabitOption = Literal["unknown", "none", "face", "body", "both"]
BeardOption = Literal["unknown", "no", "stubble", "beard"]
MakeupUsageOption = Literal["unknown", "no", "sometimes", "daily"]
GenderFocus = Literal["unisex", "feminine", "masculine"]
LinkType = Literal["direct_product", "store_search"]
StoreId = Literal["kaspi", "goldapple", "ozon", "wildberries", "monamie", "makeup"]
MemoryKind = Literal["allergy", "dislike", "like"]
CarePeriod = Literal["am", "pm", "any"]

# Stable ids are saved in profiles; names are what the catalog and the interface show.
STORE_NAMES: dict[str, str] = {
    "kaspi": "Kaspi.kz",
    "goldapple": "Золотое Яблоко",
    "ozon": "Ozon",
    "wildberries": "Wildberries",
    "monamie": "Mon Amie",
    "makeup": "MAKEUP",
}


class Product(BaseModel):
    id: str
    name: str
    brand: str
    domain: DomainType
    category: str
    variant_label: str = ""
    gender_focus: GenderFocus = "unisex"
    price_usd: float
    size_ml: int
    estimated_days_supply: int
    rating: float
    usage_time: str
    suitable_skin_types: list[str] = Field(default_factory=list)
    suitable_hair_types: list[str] = Field(default_factory=list)
    suitable_body_types: list[str] = Field(default_factory=list)
    fragrance_families: list[str] = Field(default_factory=list)
    fragrance_intensity: Optional[str] = None
    fragrance_occasions: list[str] = Field(default_factory=list)
    makeup_finish: Optional[str] = None
    makeup_coverage: Optional[str] = None
    requires_shade_match: bool = False
    target_goals: list[str] = Field(default_factory=list)
    key_ingredients: list[str] = Field(default_factory=list)
    avoid_for: list[str] = Field(default_factory=list)
    description: str
    # Products without a usable photo are drawn by the interface.
    image_url: Optional[str] = Field(default=None, pattern=r"^/static/images/products/[a-z0-9-]+\.(jpg|png|webp)$")
    image_source: Optional[str] = None
    image_is_example: bool = False
    obf_url: Optional[str] = None
    store_name: str = "Kaspi.kz"
    product_url: Optional[str] = None
    link_type: LinkType = "store_search"


class OwnedProductInput(BaseModel):
    product_id: Optional[str] = None
    custom_name: Optional[str] = None
    domain: Optional[DomainType] = None
    category: Optional[str] = None
    key_ingredients: list[str] = Field(default_factory=list)
    ingredients_known: Optional[bool] = None
    confirmed_manual: bool = False
    usage_time: Optional[str] = None
    price_usd: Optional[float] = None
    shelf_item_id: Optional[str] = None

    @model_validator(mode="after")
    def validate_identifier(self) -> "OwnedProductInput":
        if not self.product_id and not (self.custom_name and self.custom_name.strip()):
            raise ValueError("Укажите product_id или название средства.")
        return self


class ResolvedOwnedProduct(BaseModel):
    source: Literal["catalog", "custom"]
    product_id: str
    name: str
    brand: str
    domain: DomainType
    category: str
    estimated_value_usd: float = 0.0
    usage_time: str = "По необходимости"
    key_ingredients: list[str] = Field(default_factory=list)
    ingredients_known: bool = True
    compatibility_verified: bool = True
    avoid_for: list[str] = Field(default_factory=list)
    notes: str = ""
    shelf_item_id: Optional[str] = None


class OwnedResolutionCandidate(BaseModel):
    product_id: str
    name: str
    brand: str
    domain: DomainType
    domain_label: str
    category: str
    category_label: str
    price_usd: float
    display_price: str
    score: float


class OwnedResolutionResult(BaseModel):
    status: Literal["exact_match", "ambiguous", "needs_confirmation", "manual_confirmed"]
    confidence: Literal["high", "medium", "low"]
    query: str
    matched_product: Optional[ResolvedOwnedProduct] = None
    candidates: list[OwnedResolutionCandidate] = Field(default_factory=list)
    suggested_domain: Optional[DomainType] = None
    suggested_category: Optional[str] = None
    ingredients_known: bool = False
    compatibility_verified: bool = False
    message: str


class UserProfile(BaseModel):
    display_name: str = ""
    gender: GenderOption = "unspecified"
    domains: list[DomainType] = Field(default_factory=lambda: ["skincare", "haircare"])
    routine_complexity: RoutineComplexity = "standard"
    price_tier: PriceTier = "balanced"
    currency: CurrencyCode = "KZT"

    # Skincare (face)
    skin_type: Optional[str] = "combination"
    skincare_goals: list[str] = Field(default_factory=list)

    # Hair & scalp
    hair_type: Optional[str] = "wavy"
    hair_traits: list[str] = Field(default_factory=list)
    haircare_goals: list[str] = Field(default_factory=list)

    # Bodycare
    body_skin_type: Optional[str] = None
    bodycare_goals: list[str] = Field(default_factory=list)

    # Hands, lips & feet
    hands_lips_goals: list[str] = Field(default_factory=list)

    # Teeth and nails
    oral_goals: list[str] = Field(default_factory=list)
    nails_goals: list[str] = Field(default_factory=list)

    # Grooming (shaving & beard — asked independently of gender)
    shaving_habit: ShavingHabitOption = "unknown"
    has_beard: BeardOption = "unknown"
    grooming_goals: list[str] = Field(default_factory=list)

    # Fragrance
    fragrance_families: list[str] = Field(default_factory=list)
    fragrance_intensity: Optional[str] = None
    fragrance_occasions: list[str] = Field(default_factory=list)

    # Makeup (asked independently of gender)
    uses_makeup: MakeupUsageOption = "unknown"
    makeup_goals: list[str] = Field(default_factory=list)
    makeup_finish: Optional[str] = None
    makeup_coverage: Optional[str] = None
    makeup_shade_note: str = ""

    # Phototype: 1–6. "photo" when the answer about the sun was skipped: then it is shifted towards protection.
    skin_tone: Optional[SkinTone] = None
    sun_reaction: Optional[SunReaction] = None
    phototype: Optional[int] = Field(default=None, ge=1, le=6)
    phototype_source: Optional[Literal["photo", "photo_and_answer"]] = None

    # General preferences
    avoidances: list[str] = Field(default_factory=list)
    concerns_text: str = ""
    budget_usd: float = Field(default=65.0, ge=0.0, le=2000.0)
    owned_products: list[OwnedProductInput] = Field(default_factory=list)
    disliked_product_ids: list[str] = Field(default_factory=list)
    pinned_slots: dict[str, str] = Field(default_factory=dict)
    # Where the user is ready to buy. An empty list means any store.
    stores: list[StoreId] = Field(default_factory=list)
    # Catalog products ruled out by remembered allergies and dislikes. Filled by the server for each request.
    blocked_product_ids: list[str] = Field(default_factory=list, exclude=True)
    liked_text: str = Field(default="", exclude=True)
    ai_mode: AIModeOption = "auto"

    @property
    def store_names(self) -> set[str]:
        return {STORE_NAMES[s] for s in self.stores}

    @model_validator(mode="after")
    def ensure_domains_non_empty(self) -> "UserProfile":
        if not self.domains:
            self.domains = ["skincare"]
        return self


class RoutineStep(BaseModel):
    slot: str
    slot_label: str
    domain: DomainType
    domain_label: str = ""
    is_core: bool
    status: Literal["recommended", "owned"]
    product_id: str
    name: str
    brand: str
    price_usd: float
    effective_cost_usd: float
    display_price: str = ""
    price_source: str = ""
    usage_time: str
    key_ingredients: list[str] = Field(default_factory=list)
    ingredients_known: bool = True
    compatibility_verified: bool = True
    requires_shade_match: bool = False
    is_pinned: bool = False
    match_score: float = 0.0
    match_reasons: list[str] = Field(default_factory=list)
    data_limitations: list[str] = Field(default_factory=list)
    rationale: str = ""
    description: str = ""
    size_ml: Optional[int] = None
    variant_label: str = ""
    gender_focus: GenderFocus = "unisex"
    image_url: Optional[str] = None
    image_source: Optional[str] = None
    store_name: str = ""
    product_url: Optional[str] = None
    link_type: Optional[LinkType] = None
    estimated_days_supply: Optional[int] = None
    monthly_cost_usd: Optional[float] = None
    display_monthly_cost: str = ""
    shelf_item_id: Optional[str] = None


class IngredientInteraction(BaseModel):
    rule_id: str
    kind: Literal["conflict", "synergy"]
    severity: Optional[Literal["high", "medium", "info"]] = "info"
    title: str
    products: list[str]
    ingredients: list[str]
    explanation: str
    resolution: Optional[str] = None


class BudgetDiffItem(BaseModel):
    slot: str
    slot_label: str
    action: Literal["swapped", "upgraded", "downgraded", "added", "removed", "kept"]
    previous_product: Optional[str] = None
    previous_price_usd: Optional[float] = None
    new_product: Optional[str] = None
    new_price_usd: Optional[float] = None
    price_delta_usd: float = 0.0
    display_delta: str = ""
    reason: str = ""


class ToolTraceEntry(BaseModel):
    step: int
    tool_name: str
    arguments: dict
    summary: str
    duration_ms: float


class ScheduleItem(BaseModel):
    order: int
    slot: str = ""
    slot_label: str
    product_id: str = ""
    product_name: str
    status: Literal["recommended", "owned"]
    usage_note: str


class RoutineSchedule(BaseModel):
    am: list[ScheduleItem] = Field(default_factory=list)
    pm: list[ScheduleItem] = Field(default_factory=list)
    haircare: list[ScheduleItem] = Field(default_factory=list)
    body_hands: list[ScheduleItem] = Field(default_factory=list)
    grooming: list[ScheduleItem] = Field(default_factory=list)
    optional_extras: list[ScheduleItem] = Field(default_factory=list)


class RoutineResponse(BaseModel):
    ai_mode_used: Literal["llm_agent", "local_rag_agent"]
    model_used: str
    currency: CurrencyCode = "KZT"
    fx_disclosure: str = ""
    budget_usd: float
    total_new_spend_usd: float
    remaining_budget_usd: float
    owned_savings_usd: float
    estimated_monthly_cost_usd: float
    display_budget: str = ""
    display_total_spend: str = ""
    display_remaining: str = ""
    display_owned_savings: str = ""
    display_monthly_cost: str = ""
    is_complete_routine: bool = True
    steps: list[RoutineStep]
    schedule: RoutineSchedule
    conflicts: list[IngredientInteraction] = Field(default_factory=list)
    synergies: list[IngredientInteraction] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    budget_solutions: list[str] = Field(default_factory=list)
    unresolved_owned: list[str] = Field(default_factory=list)
    summary: str
    budget_diff: list[BudgetDiffItem] = Field(default_factory=list)
    tool_trace: list[ToolTraceEntry] = Field(default_factory=list)
    missing_slots: list[str] = Field(default_factory=list)
    missing_slot_labels: list[str] = Field(default_factory=list)
    # Missing steps that the chosen stores do not sell in our catalog at any price.
    unavailable_slot_labels: list[str] = Field(default_factory=list)


class RebalanceRequest(BaseModel):
    profile: UserProfile
    new_budget_usd: float = Field(ge=0.0, le=2000.0)
    previous_steps: list[RoutineStep] = Field(default_factory=list)


class ReplaceStepRequest(BaseModel):
    slot: str
    new_product_id: str
    pin_after_replace: bool = True


class PinStepRequest(BaseModel):
    slot: str
    product_id: Optional[str] = None
    pinned: bool = True


def _check_date(value: Optional[str]) -> Optional[str]:
    """Keep the text as it was sent, but refuse what cannot be read back as a date."""
    if value:
        try:
            date.fromisoformat(value[:10])
        except ValueError:
            raise ValueError("Проверьте дату.") from None
    return value


ShelfDate = Annotated[Optional[str], AfterValidator(_check_date)]


def check_image(data_url: str) -> None:
    """The content has to be the picture that the prefix promises, not only to be named like one."""
    match = re.fullmatch(r"data:image/(jpeg|png|webp);base64,([A-Za-z0-9+/]+={0,2})", data_url)
    try:
        head = base64.b64decode(match[2], validate=True)[:12] if match else b""
    except binascii.Error:
        head = b""
    signature = {"jpeg": head[:3] == b"\xff\xd8\xff", "png": head[:8] == b"\x89PNG\r\n\x1a\n",
                 "webp": head[:4] == b"RIFF" and head[8:12] == b"WEBP"}
    if not match or not signature[match[1]]:
        raise ValueError("Это не похоже на фото. Выберите JPEG, PNG или WebP.")


class ShelfItemCreate(BaseModel):
    product_id: Optional[str] = None
    name: Optional[str] = Field(default=None, max_length=300)
    brand: str = Field(default="", max_length=120)
    domain: Optional[DomainType] = None
    category: Optional[str] = None
    status: ShelfStatus = "using"
    in_active_routine: Optional[bool] = None
    opened_date: ShelfDate = None
    pao_months: Optional[int] = Field(default=None, ge=1, le=60)
    estimated_days_supply: Optional[int] = Field(default=None, ge=1, le=1500)
    notes: str = Field(default="", max_length=2000)
    price_usd: Optional[float] = Field(default=None, ge=0.0)
    ingredients_known: Optional[bool] = None
    key_ingredients: list[str] = Field(default_factory=list)
    usage_time: Optional[str] = None


class ShelfItemUpdate(BaseModel):
    name: Optional[str] = Field(default=None, max_length=300)
    brand: Optional[str] = Field(default=None, max_length=120)
    domain: Optional[DomainType] = None
    category: Optional[str] = None
    status: Optional[ShelfStatus] = None
    in_active_routine: Optional[bool] = None
    opened_date: ShelfDate = None
    pao_months: Optional[int] = Field(default=None, ge=1, le=60)
    estimated_days_supply: Optional[int] = Field(default=None, ge=1, le=1500)
    notes: Optional[str] = Field(default=None, max_length=2000)
    price_usd: Optional[float] = Field(default=None, ge=0.0)
    key_ingredients: Optional[list[str]] = None
    ingredients_known: Optional[bool] = None


class ProposalAction(BaseModel):
    action_type: Literal[
        "replace_slot",
        "update_budget",
        "set_complexity",
        "mark_owned",
        "mark_disliked",
        "remove_slot",
        "add_wishlist",
        "add_shelf",
        "update_profile",
        "rename",
        "navigate",
        "build_routine",
        "remember",
    ]
    memory_kind: Optional[MemoryKind] = None
    memory_text: Optional[str] = Field(default=None, max_length=80)
    slot: Optional[str] = None
    product_id: Optional[str] = None
    product_name: Optional[str] = None
    old_product_name: Optional[str] = None
    new_budget_usd: Optional[float] = None
    new_complexity: Optional[RoutineComplexity] = None
    profile_patch: Optional[dict[str, Any]] = None
    price_delta_usd: float = 0.0
    display_delta: str = ""
    reason: str = ""


class ChatProposal(BaseModel):
    title: str
    summary: str
    actions: list[ProposalAction] = Field(default_factory=list)
    total_price_delta_usd: float = 0.0
    display_total_delta: str = ""
    projected_spend_usd: Optional[float] = None
    display_projected_spend: str = ""


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=2000)


class ChatApplyRequest(BaseModel):
    message_id: str
    decision: Literal["apply", "reject"] = "apply"


class WorkspaceCurrencyUpdate(BaseModel):
    currency: CurrencyCode


class WorkspaceIdentityUpdate(BaseModel):
    display_name: Optional[str] = Field(default=None, max_length=60)
    avatar_data_url: Optional[str] = None
    remove_avatar: bool = False
    bio: Optional[str] = Field(default=None, max_length=160)

    @model_validator(mode="after")
    def validate_avatar(self) -> "WorkspaceIdentityUpdate":
        if self.avatar_data_url is not None and self.avatar_data_url != "":
            allowed = (
                "data:image/jpeg;base64,",
                "data:image/png;base64,",
                "data:image/webp;base64,",
            )
            if not self.avatar_data_url.startswith(allowed):
                raise ValueError("Поддерживаются только изображения JPEG, PNG или WebP.")
            if len(self.avatar_data_url) > 650_000:
                raise ValueError("Размер изображения слишком велик после сжатия (лимит ~450 КБ).")
            check_image(self.avatar_data_url)
        return self


class StoresUpdate(BaseModel):
    stores: list[StoreId] = Field(default_factory=list)


class PriceTierUpdate(BaseModel):
    price_tier: PriceTier


class PhototypeUpdate(BaseModel):
    """What the selfie dialog found. All empty removes the phototype. The photo itself never reaches the server."""
    skin_tone: Optional[SkinTone] = None
    sun_reaction: Optional[SunReaction] = None
    phototype: Optional[int] = Field(default=None, ge=1, le=6)
    phototype_source: Optional[Literal["photo", "photo_and_answer"]] = None


class CareMarkRequest(BaseModel):
    day: date
    period: CarePeriod
    item_id: Optional[str] = None  # None marks the whole part of the day
    done: bool = True


class PurchaseCreate(BaseModel):
    product_id: Optional[str] = None
    shelf_item_id: Optional[str] = None
    price_usd: float = Field(ge=0.0, le=2000.0)
    purchased_on: date
    opened: bool = False
    replaces_item_id: Optional[str] = None  # the shelf item that a cheaper analogue takes over from


class MemoryCreate(BaseModel):
    kind: MemoryKind
    text: str = Field(min_length=2, max_length=80)


class AudienceUpdate(BaseModel):
    gender: GenderOption


class CityUpdate(BaseModel):
    city: Optional[str] = None


class ScanRequest(BaseModel):
    image: Optional[str] = Field(default=None, max_length=6_000_000)
    code: Optional[str] = Field(default=None, max_length=20)

    @model_validator(mode="after")
    def need_something(self) -> "ScanRequest":
        if not self.image and not self.code:
            raise ValueError("Нужно фото или штрихкод.")
        return self


class CompositionRequest(BaseModel):
    text: str = Field(min_length=3, max_length=6000)
    shelf_item_id: Optional[str] = None  # save the recognized ingredients to this product


class PriceNoteCreate(BaseModel):
    product_id: Optional[str] = None
    shelf_item_id: Optional[str] = None
    store: str = Field(min_length=2, max_length=40)
    price_usd: float = Field(gt=0.0, le=2000.0)
    seen_on: date


DiaryTag = Literal["calm", "dry", "oily", "breakouts", "redness", "itch"]


class DiaryEntryCreate(BaseModel):
    day: date
    tags: list[DiaryTag] = Field(default_factory=list, max_length=6)
    note: str = Field(default="", max_length=500)
    photo: Optional[str] = Field(default=None, max_length=900_000, pattern=r"^data:image/jpeg;base64,[A-Za-z0-9+/=]+$")
    thumb: Optional[str] = Field(default=None, max_length=60_000, pattern=r"^data:image/jpeg;base64,[A-Za-z0-9+/=]+$")

    @model_validator(mode="after")
    def need_something(self) -> "DiaryEntryCreate":
        if not (self.tags or self.note.strip() or self.photo):
            raise ValueError("Добавьте отметку, заметку или фото.")
        for picture in (self.photo, self.thumb):
            if picture:
                check_image(picture)
        return self


class ShareSettings(BaseModel):
    """What a visitor with the link can see. Budget, login and avoidances are never shared."""

    show_shelf: bool = True
    show_plan: bool = True
    show_about: bool = False


class RegisterRequest(BaseModel):
    login: str = Field(min_length=3, max_length=64)
    password: str = Field(min_length=6, max_length=128)
    display_name: str = Field(default="", max_length=60)
    gender_profile: AccountGenderProfile = "individual"


class PasswordChangeRequest(BaseModel):
    current_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=6, max_length=128)


class LoginRequest(BaseModel):
    login: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=128)


class AccountProfileModeUpdate(BaseModel):
    gender_profile: AccountGenderProfile


class UserPublic(BaseModel):
    id: str
    login: str
    display_name: str
    gender_profile: AccountGenderProfile
    gender_profile_label: str
    workspace_id: str
    created_at: str


FeedbackCategory = Literal["bug", "catalog", "idea"]


class FeedbackCreate(BaseModel):
    category: FeedbackCategory = "bug"
    summary: str = Field(min_length=3, max_length=140)
    description: str = Field(default="", max_length=2000)
    product_id: Optional[str] = Field(default=None, max_length=64)
    product_name: str = Field(default="", max_length=180)
    page_view: str = Field(default="", max_length=40)
