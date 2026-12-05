"""Pydantic schemas for RoutineMatch AI."""

from __future__ import annotations

from typing import Literal, Optional
from pydantic import BaseModel, Field, model_validator


DomainType = Literal["skincare", "haircare"]
AIModeOption = Literal["auto", "local", "llm"]


class Product(BaseModel):
    id: str
    name: str
    brand: str
    domain: DomainType
    category: str
    price_usd: float
    size_ml: int
    estimated_days_supply: int
    rating: float
    usage_time: str
    suitable_skin_types: list[str] = Field(default_factory=list)
    suitable_hair_types: list[str] = Field(default_factory=list)
    target_goals: list[str] = Field(default_factory=list)
    key_ingredients: list[str] = Field(default_factory=list)
    avoid_for: list[str] = Field(default_factory=list)
    description: str


class OwnedProductInput(BaseModel):
    product_id: Optional[str] = None
    custom_name: Optional[str] = None
    domain: Optional[DomainType] = None
    category: Optional[str] = None
    key_ingredients: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_identifier(self) -> "OwnedProductInput":
        if not self.product_id and not (self.custom_name and self.custom_name.strip()):
            raise ValueError("Provide either product_id or custom_name for an owned product.")
        return self


class ResolvedOwnedProduct(BaseModel):
    source: Literal["catalog", "custom"]
    product_id: str
    name: str
    brand: str
    domain: DomainType
    category: str
    estimated_value_usd: float = 0.0
    usage_time: str = "AM/PM"
    key_ingredients: list[str] = Field(default_factory=list)
    avoid_for: list[str] = Field(default_factory=list)
    notes: str = ""


class UserProfile(BaseModel):
    domains: list[DomainType] = Field(default_factory=lambda: ["skincare", "haircare"])
    skin_type: Optional[str] = "combination"
    hair_type: Optional[str] = "wavy"
    hair_traits: list[str] = Field(default_factory=list)
    skincare_goals: list[str] = Field(default_factory=list)
    haircare_goals: list[str] = Field(default_factory=list)
    avoidances: list[str] = Field(default_factory=list)
    concerns_text: str = ""
    budget_usd: float = Field(default=65.0, ge=0.0, le=1000.0)
    owned_products: list[OwnedProductInput] = Field(default_factory=list)
    ai_mode: AIModeOption = "auto"

    @model_validator(mode="after")
    def ensure_domains_non_empty(self) -> "UserProfile":
        if not self.domains:
            self.domains = ["skincare", "haircare"]
        return self


class RoutineStep(BaseModel):
    slot: str
    slot_label: str
    domain: DomainType
    is_core: bool
    status: Literal["recommended", "owned"]
    product_id: str
    name: str
    brand: str
    price_usd: float
    effective_cost_usd: float
    usage_time: str
    key_ingredients: list[str] = Field(default_factory=list)
    match_score: float = 0.0
    rationale: str = ""
    estimated_days_supply: Optional[int] = None
    monthly_cost_usd: Optional[float] = None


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
    reason: str = ""


class ToolTraceEntry(BaseModel):
    step: int
    tool_name: str
    arguments: dict
    summary: str
    duration_ms: float


class ScheduleItem(BaseModel):
    order: int
    slot_label: str
    product_name: str
    status: Literal["recommended", "owned"]
    usage_note: str


class RoutineSchedule(BaseModel):
    am: list[ScheduleItem] = Field(default_factory=list)
    pm: list[ScheduleItem] = Field(default_factory=list)
    haircare: list[ScheduleItem] = Field(default_factory=list)


class RoutineResponse(BaseModel):
    ai_mode_used: Literal["llm_agent", "local_rag_agent"]
    model_used: str
    budget_usd: float
    total_new_spend_usd: float
    remaining_budget_usd: float
    owned_savings_usd: float
    estimated_monthly_cost_usd: float
    steps: list[RoutineStep]
    schedule: RoutineSchedule
    conflicts: list[IngredientInteraction] = Field(default_factory=list)
    synergies: list[IngredientInteraction] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    summary: str
    budget_diff: list[BudgetDiffItem] = Field(default_factory=list)
    tool_trace: list[ToolTraceEntry] = Field(default_factory=list)
    missing_slots: list[str] = Field(default_factory=list)


class RebalanceRequest(BaseModel):
    profile: UserProfile
    new_budget_usd: float = Field(ge=0.0, le=1000.0)
    previous_steps: list[RoutineStep] = Field(default_factory=list)
