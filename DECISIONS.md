# DECISIONS.md — Architecture & Engineering Decisions

This log records key technical decisions made during the development of **RoutineMatch AI**, including alternatives considered and adjustments made when initial assumptions or agent suggestions fell short.

---

## Decision 1: Hybrid Semantic RAG + Exact MCKP Optimizer + Tool-Using Agent (vs. Pure LLM Prompting)
- **Date**: 2026-12-05 (MVP Bootstrap)
- **Context**: A naive approach would send the entire product catalog inside one LLM prompt and ask GPT/Gemini to "pick a routine under $60".
- **Why we rejected pure prompting**:
  1. LLMs frequently make arithmetic errors on budget sums, hallucinate product prices, or silently drop owned items.
  2. Sending a full catalog on every slider drag is slow, expensive, and fails completely on a clean grading machine without an API key.
  3. The course rubric explicitly rejects thin "chat with GPT" wrappers.
- **Decision**: Separate concerns cleanly:
  - **Hybrid Semantic RAG (`retriever.py`)** handles natural-language concern matching (TF-IDF n-grams + structured profile/ingredient matching).
  - **Ingredient Graph (`compatibility.py`)** deterministically detects dermatological/trichological conflicts and synergies (including against owned items).
  - **Exact DP MCKP Optimizer (`optimizer.py`)** guarantees globally optimal slot selection within exact budget constraints and enables sub-50ms live budget slider rebalancing.
  - **Tool-Using Agent (`agent.py`)** orchestrates these tools via OpenAI-compatible function calling (with an offline Local RAG fallback when no `LLM_API_KEY` is configured).

## Decision 2: FastAPI Single-Process Server Serving a Zero-Build Frontend
- **Date**: 2026-12-05 (MVP Bootstrap)
- **Context**: We considered a React + Vite frontend alongside a FastAPI backend vs. FastAPI serving a clean Vanilla ES6 + CSS SPA.
- **Decision**: Use FastAPI serving `frontend/` directly for the MVP.
- **Rationale**:
  - Guarantees a 3-command clean-machine setup (`venv` -> `pip install` -> `python run.py`) with zero Node/CORS friction during the 15-minute live defense.
  - Keeps every line readable and explainable by all three teammates.
  - Frontend cleanly consumes JSON REST endpoints (`/api/catalog`, `/api/routine/generate`, `/api/routine/rebalance`), so migrating to React later remains trivial if desired.

## Decision 3: Canonical USD Pricing with Instant KZT (₸) Display Toggle
- **Date**: 2026-12-05 (MVP Bootstrap)
- **Context**: Our team and defense are in Kazakhstan (Narxoz University), while product documentation, tests, and international skincare catalogs are primarily denominated in USD.
- **Decision**: Store canonical prices in `data/products.json` as realistic USD retail prices (`price_usd`) and provide a live `USD ($) / KZT (₸)` toggle in the web UI (default conversion rate `1 USD = 500 KZT`, configurable).
- **Rationale**: Keeps unit tests, evaluation budgets, and DP integer quantization clean while staying immediately intuitive for Kazakhstani users during the live demo.

## Decision 4: Supporting Both Catalog & Free-Text Custom Owned Products
- **Date**: 2026-12-05 (MVP Bootstrap)
- **Context**: Real users rarely own *only* products present in our 72-item catalog.
- **Decision**: Allow users to add owned products either from the searchable catalog picker OR by typing any custom product name/type (e.g., `"The Ordinary Glycolic Acid 7% Toning Solution"`).
- **Implementation**: `catalog.py` runs fuzzy catalog matching first; if unmatched, an ingredient & slot keyword extractor infers the routine slot and active ingredients (`retinol`, `salicylic_acid`, `glycolic_acid`, `vitamin_c`, `benzoyl_peroxide`, `ceramides`, `sulfates`, etc.) so conflict checking and `$0` slot coverage still work accurately.

## Decision 5: Agent Mistake Caught During Design — Conflict Resolution vs. Greedy Selection
- **Date**: 2026-12-05 (MVP Bootstrap)
- **Issue**: Initial optimizer design picked the top-scoring item per slot independently inside DP, which could occasionally pair a Retinol serum with a Glycolic Acid exfoliant in the same PM routine when both scored high for `anti_aging` + `brightening`.
- **How we noticed & fixed it**: We explicitly added post-DP conflict repair and penalty-aware candidate pruning in `optimizer.py` plus dedicated regression test cases (`test_retinol_aha_conflict_avoided` and evaluation cases with owned Retinol) so high-severity conflicts are resolved automatically either by swapping to a compatible active or separating AM/PM / alternating-night schedules with explicit safety warnings.

## Decision 6: Evaluation-Driven Catalog Expansion & Set-Cover Goal Refinement
- **Date**: 2026-12-05 (MVP Verification)
- **Issue**: Running our first 20-case evaluation (`eval/run_eval.py`) flagged two real gaps:
  1. `case-04` (dry skin + damaged hair + `fragrance_sensitive`) dropped to 40% goal recall because our initial 72-product catalog lacked fragrance-free haircare repair/frizz products, and the evaluator didn't credit custom owned products' parsed active ingredients (`retinol` -> `anti_aging`).
  2. `case-05` (`pregnancy_unsafe`, goals `anti_aging`, `brightening`, `hydration`) stacked multiple hydrating products while leaving `brightening` uncovered because per-slot DP scores each slot independently without checking routine-wide goal diversity.
- **How we fixed it**:
  1. Expanded the curated catalog from 72 to 76 products by adding real fragrance-free hair repair/frizz options (`SEEN Fragrance-Free Shampoo`, `The Ordinary Behentrimonium Chloride 2% Conditioner`, `Curlsmith Fragrance-Free Shine Cream`) and a budget acne cleanser (`Neutrogena Oil-Free Acne Wash 2% SA`).
  2. Added a conflict-safe, budget-preserving set-cover refinement pass (`_improve_goal_coverage`) in `optimizer.py` so uncovered user goals are filled whenever an eligible candidate fits the remaining budget.
  3. Updated `eval/run_eval.py` to credit inferred active ingredients of custom owned products toward goal recall.

## Decision 7: UX Simplification, Strict Product Recognition, SQLite Persistence & 6-Category Expansion (v0.2)
- **Date**: 2026-12-05 (Product Refinement)
- **Problems Identified in v0.1 MVP**:
  1. Unrecognized or cross-category owned items like `"Dior Sauvage Eau de Parfum"` and `"My Unknown Soap ZZZ123"` silently fell through into `skincare / serum_treatment`, corrupting routines and implying false compatibility checks.
  2. Reloading the page wiped user profile, shelf, and routine state.
  3. Currency formatting leaked USD inside KZT summaries/diffs, and default currency wasn't KZT.
  4. Technical labels (`Local RAG`, `MCKP`, `Quick Demo Profiles`, tool traces) cluttered the main screen.
- **Decisions Implemented**:
  1. Added `DESIGN.md` with shared CSS tokens and rebuilt the UI in Russian with 4 calm tabs (`Моя рутина`, `Моя полка`, `ИИ-ассистент`, `Профиль`), a 4-step guided wizard with complexity levels (`minimal` / `standard` / `extended`), and a hidden Demo & Diagnostics modal.
  2. Replaced fallback guessing with explicit `exact_match` / `ambiguous` / `needs_confirmation` / `manual_confirmed` recognition requiring at least one distinctive brand/product token match, never guessing unknown categories or ingredients, and explicitly flagging unverified compositions.
  3. Expanded the curated verifiable catalog to 109 products across 6 domains (`skincare`, `haircare`, `bodycare`, `hands_lips`, `fragrance`, `makeup`), with explicit shade-selection disclaimers for makeup and intensity/occasion matching for fragrance.
  4. Added lightweight workspace-isolated SQLite persistence (`app/storage.py`), unified KZT-default formatting (`app/currency.py`), single-slot replacement with pinning, and a contextual chat assistant (`app/ai/assistant.py`) using an explicit preview-and-apply confirmation pattern with honest LLM availability reporting.
