"""FastAPI backend server for RoutineMatch AI (API + static SPA)."""

from __future__ import annotations

from typing import Optional

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.ai.agent import RoutineMatchAgent
from app.catalog import SLOT_METADATA, get_catalog
from app.config import FRONTEND_DIR, settings
from app.models import OwnedProductInput, RebalanceRequest, RoutineResponse, UserProfile


app = FastAPI(
    title="RoutineMatch AI",
    description="Personalized Skincare & Haircare Routine Builder on a Budget (Hybrid Semantic RAG + MCKP Optimizer + Tool-Using Agent).",
    version="0.1.0-mvp",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


def _get_agent() -> RoutineMatchAgent:
    if not hasattr(app.state, "agent"):
        catalog = get_catalog()
        app.state.agent = RoutineMatchAgent(catalog)
    return app.state.agent


@app.get("/api/health")
def health() -> dict:
    catalog = get_catalog()
    return {
        "status": "ok",
        "catalog_size": len(catalog.products),
        "llm_configured": settings.llm_configured,
        "ai_mode_config": settings.routinematch_ai_mode,
        "llm_model": settings.llm_model if settings.llm_configured else "hybrid-tfidf-rag + mckp-dp-v1",
    }


@app.get("/api/metadata")
def metadata() -> dict:
    catalog = get_catalog()
    return {
        "slots": SLOT_METADATA,
        "skin_types": ["oily", "dry", "combination", "sensitive", "normal", "acne_prone"],
        "hair_types": ["straight", "wavy", "curly", "coily"],
        "hair_traits": ["oily_scalp", "dry_scalp", "fine", "thick", "damaged", "color_treated"],
        "skincare_goals": [
            "acne_control",
            "hydration",
            "barrier_repair",
            "brightening",
            "anti_aging",
            "oil_control",
            "soothing",
            "pore_refining",
        ],
        "haircare_goals": [
            "dandruff_control",
            "scalp_health",
            "damage_repair",
            "frizz_control",
            "hydration",
            "volume",
            "hair_growth",
            "curl_definition",
        ],
        "avoidances": [
            {"id": "fragrance_sensitive", "label": "Fragrance-Free"},
            {"id": "pregnancy_unsafe", "label": "Pregnancy-Safe (No Retinoids)"},
            {"id": "sulfate_sensitive", "label": "Sulfate-Free"},
            {"id": "fungal_acne", "label": "Fungal-Acne Safe"},
            {"id": "silicone_free", "label": "Silicone-Free"},
            {"id": "alcohol_sensitive", "label": "Alcohol-Free"},
        ],
        "catalog_count": len(catalog.products),
    }


@app.get("/api/catalog")
def list_catalog(
    domain: Optional[str] = Query(default=None),
    category: Optional[str] = Query(default=None),
    max_price: Optional[float] = Query(default=None, ge=0.0),
    q: Optional[str] = Query(default=None),
) -> dict:
    catalog = get_catalog()
    items = catalog.filter_products(domain=domain, category=category, max_price=max_price, query=q)
    return {
        "count": len(items),
        "products": [p.model_dump() for p in items],
    }


@app.post("/api/owned/resolve")
def resolve_owned(item: OwnedProductInput) -> dict:
    catalog = get_catalog()
    resolved = catalog.resolve_owned_products([item])
    if not resolved:
        raise HTTPException(status_code=400, detail="Unable to resolve owned product.")
    return resolved[0].model_dump()


@app.post("/api/routine/generate", response_model=RoutineResponse)
def generate_routine(profile: UserProfile) -> RoutineResponse:
    agent = _get_agent()
    return agent.build_routine(profile)


@app.post("/api/routine/rebalance", response_model=RoutineResponse)
def rebalance_routine(req: RebalanceRequest) -> RoutineResponse:
    agent = _get_agent()
    old_budget = req.profile.budget_usd
    updated_profile = req.profile.model_copy(update={"budget_usd": req.new_budget_usd})
    # Fast deterministic MCKP re-solve keeps slider interaction instant (<50ms)
    return agent.build_routine(
        profile=updated_profile,
        previous_steps=req.previous_steps,
        previous_budget_usd=old_budget,
        force_fast_local=True,
    )


if FRONTEND_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(FRONTEND_DIR)), name="static")

    @app.get("/", include_in_schema=False)
    def serve_index() -> FileResponse:
        return FileResponse(str(FRONTEND_DIR / "index.html"))
