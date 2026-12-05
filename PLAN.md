# PLAN.md — RoutineMatch AI

## 1. Project Overview
**RoutineMatch AI** is a personalized skincare and haircare routine builder designed for users shopping on a realistic budget. Instead of suggesting expensive hype products or conflicting actives, RoutineMatch AI searches a curated product catalog, accounts for products the user already owns, checks dermatological/trichological ingredient compatibility, and builds a complete AM/PM/Weekly routine that strictly fits the user's budget — dynamically re-optimizing whenever the budget changes.

### Team Members
| Member | Student ID | Primary Ownership (MVP → v1.0) |
|---|---|---|
| **Kadylbek Beknazar** | S23070076 | AI Agent Loop, Hybrid Semantic RAG Retriever, FastAPI Architecture, Evaluation Benchmark |
| **Bektassuly Daulet** | S23070511 | Curated Skincare & Haircare Catalog, Ingredient Compatibility Graph, MCKP Budget Optimizer, Unit Tests |
| **Togyzbay Rauan** | — | Web Frontend (Profile Builder, Owned-Product Pantry, Live Budget Slider & Diff View, AI Trace Inspector), UX & Documentation |

---

## 2. Substantive AI Architecture
RoutineMatch AI goes well beyond a chat wrapper by combining four cooperating components:

1. **Hybrid Semantic RAG Retriever (`app/ai/retriever.py`)**
   - Indexes a curated corpus of 72+ real skincare and haircare products (`data/products.json`) with rich formulation metadata (ingredients, skin/hair suitability, target goals, contraindications, usage timing, supply duration).
   - Combines TF-IDF character + word n-gram cosine similarity (for free-text concerns like *"flaky patches near nose and heat-damaged frizzy ends"*) with structured compatibility scoring and hard allergen/sensitivity filters (e.g., fragrance-free, sulfate-free, pregnancy-safe).

2. **Ingredient Conflict & Synergy Engine (`app/ai/compatibility.py`)**
   - Uses a structured dermatological/trichological interaction graph (`data/ingredient_rules.json`) to detect severe conflicts (e.g., Retinol + Glycolic/Salicylic acid in the same PM layer, Retinol + Benzoyl Peroxide oxidation, Sulfates on color-treated/curly hair) and beneficial synergies (e.g., Vitamin C + SPF, Retinol + Ceramides, Niacinamide + Salicylic Acid).
   - Evaluates **both recommended products and already-owned products** (including free-text custom products parsed into routine slots and active ingredients).

3. **Exact Budget Optimizer (`app/ai/optimizer.py`)**
   - Models routine assembly as a **Multiple-Choice Knapsack Problem (MCKP)** solved via dynamic programming over discrete dollar budgets.
   - Marks already-owned slots as `$0` so remaining funds target genuine gaps.
   - Protects core routine essentials (cleanser, moisturizer, sunscreen; shampoo, conditioner) before adding targeted treatments/masks.
   - When the user adjusts their budget, re-solves globally and produces an explicit **Budget Diff** explaining every swap, upgrade, or trim.

4. **Tool-Using Routine Agent Loop (`app/ai/agent.py`)**
   - Executes a multi-step tool-calling loop with four deterministic tools:
     1. `analyze_owned_products`
     2. `search_catalog`
     3. `check_ingredient_interactions`
     4. `optimize_routine_budget`
   - Supports any OpenAI-compatible LLM endpoint (OpenRouter, OpenAI, Gemini, Groq, Ollama) via `.env`, AND includes a zero-key deterministic **Local RAG + Optimizer Mode** so the app, tests, and evaluation run reliably on any clean machine.
   - Returns a full **Tool Execution Trace** so users and graders can inspect every tool call and verify zero catalog hallucinations.

---

## 3. MVP Scope (Checkpoint Milestone)
- [x] Curated catalog of 72+ real skincare & haircare products across 8 routine slots (`cleanser`, `toner_exfoliant`, `serum_treatment`, `moisturizer`, `sunscreen`, `shampoo`, `conditioner`, `hair_treatment`).
- [x] Curated ingredient conflict & synergy knowledge base (`data/ingredient_rules.json`).
- [x] Hybrid Semantic RAG retriever with allergy/sensitivity exclusions.
- [x] Owned-product integration (both catalog picker and custom free-text product parser) with `$0` slot accounting and cross-ingredient conflict checks.
- [x] Dynamic Programming MCKP budget optimizer with live budget-change re-optimization and swap diff explanations.
- [x] Tool-using AI agent orchestrator (OpenAI-compatible LLM tool loop + Local RAG fallback) with full trace logging.
- [x] FastAPI REST API + responsive single-page web UI (Profile builder, Owned Pantry, Live Budget Slider, AM/PM/Weekly schedule, Currency toggle USD/KZT, AI Tool Trace viewer).
- [x] Automated `pytest` suite covering catalog, compatibility, optimizer, retriever, and API.
- [x] Automated evaluation harness (`eval/run_eval.py`) comparing RoutineMatch AI against a Naive Price/Rating Baseline across 20 benchmark user profiles.

## 4. Stretch Goals (Post-Checkpoint → v1.0)
1. **Live LLM Mode Benchmarking**: Run side-by-side evaluation comparing Baseline vs Local Hybrid RAG vs OpenRouter/Gemini Tool-Calling Agent on explanation quality rubric (human + LLM-as-judge).
2. **Cost-per-Month & Refill Timeline**: Estimate monthly maintenance cost based on `estimated_days_supply` and flag when each product runs out.
3. **Kazakhstan Retailer Price Localization & Product Expansion**: Expand catalog to 120+ items with localized KZT price benchmarks and bilingual (EN/RU) concern parsing.
4. **Routine Export & Comparison**: Side-by-side comparison of "Essential Budget" vs "Balanced" vs "Complete Care" tiers + printable/shareable routine card.

---

## 5. Evaluation Plan
We measure AI quality objectively on 20 hand-crafted user profiles (`eval/test_cases.json`) against a **Naive Baseline** (selects cheapest popular items per category without semantic matching, ingredient conflict rules, or owned-product parsing):

| Metric | Target | What It Measures |
|---|---|---|
| **Budget Compliance Rate** | 100% | Total new spend `<= budget_usd` |
| **Catalog Grounding Rate** | 100% | Zero hallucinated products or invented prices |
| **Profile Compatibility Precision** | >= 90% | Products match skin/hair type and obey avoidances (e.g., pregnancy-safe, fragrance-free) |
| **Goal Coverage Recall** | >= 85% | Requested skincare/haircare goals are addressed by selected products/actives |
| **Ingredient Safety Rate** | >= 95% | Zero unresolved high-severity ingredient conflicts (including vs owned items) |
| **Owned-Product Integration Rate** | 100% | Already-owned slots are reused at `$0` instead of re-bought |
| **Budget Shift Adaptation** | 100% | Lowering budget strictly reduces spend while preserving core steps |

---

## 6. Repository & Engineering Standards
- No secrets committed to git; `.env` is gitignored and `.env.example` documents all variables.
- Clean-machine reproducibility: `python -m venv .venv`, `pip install -r requirements.txt`, `python run.py`.
- All three team members contribute commits and update `DECISIONS.md`, `agent-logs/`, and `REFLECTION.md` before the `v1.0` code freeze.
