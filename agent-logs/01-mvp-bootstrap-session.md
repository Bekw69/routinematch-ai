# Agent Session Log 01 — RoutineMatch AI MVP Architecture, Build & Verification

- **Date**: 2026-12-05
- **Participant**: Kadylbek Beknazar (S23070076)
- **Agentic Tool**: Antigravity CLI (Google)
- **Goal**: Plan, build, verify, and benchmark the working MVP of **RoutineMatch AI** following the Narxoz Final Project requirements (plan-first commit history, substantive AI feature, baseline evaluation, clean-machine reproducibility, zero committed secrets).

---

## 1. Prompt & Planning Phase
- Provided the full project requirements, team roster (`Kadylbek Beknazar`, `Bektassuly Daulet`, `Togyzbay Rauan`), and RoutineMatch AI concept:
  - Personalized skincare & haircare routine builder based on skin type, hair type, goals, and budget.
  - Dynamic re-optimization when the budget changes.
  - Accounts for products the user already owns.
- Verified local environment (`Python 3.13.2`, `git 2.49.0`, clean `.venv` setup).
- **Plan-First Commit**: Authored and committed `PLAN.md`, `AGENTS.md`, `DECISIONS.md`, `REFLECTION.md`, `.gitignore`, `.env.example`, and `requirements.txt` (`commit 8aac28b`) *before* creating application code.

## 2. Substantive AI Design & Implementation
Rather than building a thin LLM chat wrapper, we designed a four-module AI stack under `app/ai/`:
1. **Curated Domain Corpus (`data/products.json`, `data/ingredient_rules.json`)**:
   - 72 real skincare & haircare products across 8 slots with realistic prices, supply durations, ingredients, suitability tags, and avoidance flags.
   - Dermatological/trichological conflict & synergy rules (Retinol + AHA/BHA/BPO conflicts, Vitamin C + BPO oxidation, Sulfates + Keratin, Vitamin C + SPF synergy, Retinol + Ceramides buffering, etc.).
2. **Hybrid Semantic RAG Retriever (`app/ai/retriever.py`)**:
   - Word (1–2 gram) + Character (3–5 gram) TF-IDF semantic cosine similarity with symptom-to-concept query expansion (e.g., *"red flaky patches near nose"* -> soothing/ceramides/centella; *"bleached snapping curls"* -> bond_repair/keratin/sulfate-free).
   - Hard enforcement of explicit and free-text inferred avoidances (`pregnancy_unsafe`, `fragrance_sensitive`, `sulfate_sensitive`, `fungal_acne`, `silicone_free`, `alcohol_sensitive`).
3. **Exact DP MCKP Budget Optimizer (`app/ai/optimizer.py`)**:
   - Quantizes budgets to `$0.50` increments and solves the Multiple-Choice Knapsack Problem exactly via dynamic programming.
   - Integrates owned products (catalog IDs or parsed custom free-text products) at `$0` new spend and runs cross-item conflict checks against them.
   - Added conflict-aware candidate pruning + post-DP pairwise conflict repair after recognizing that independent slot DP could pair Retinol with Glycolic Acid.
   - Built `compute_budget_diff` to produce slot-by-slot swap/upgrade/downgrade/trim explanations during live budget slider drags.
4. **Tool-Using Agent Loop (`app/ai/agent.py`)**:
   - Exposes 4 explicit tools (`analyze_owned_products`, `search_catalog`, `optimize_routine_budget`, `check_ingredient_interactions`) for OpenAI-compatible LLM function calling (OpenRouter, OpenAI, Gemini, Groq, Ollama via `.env`) plus a zero-key deterministic Local Hybrid RAG fallback with full execution trace logging.

## 3. Backend, Interactive Frontend & Testing
- Built FastAPI server (`app/main.py`) with REST endpoints (`/api/health`, `/api/metadata`, `/api/catalog`, `/api/owned/resolve`, `/api/routine/generate`, `/api/routine/rebalance`) serving a zero-build responsive web SPA (`frontend/`).
- Included 3 one-click demo profiles, owned-product pantry (catalog + custom active parser), live budget slider with diff view, USD/KZT currency toggle, AM/PM/Hair schedule view, ingredient safety audit, catalog explorer, and collapsible AI Agent Tool Trace inspector.
- Authored 5 `pytest` test modules (`tests/`) and a 20-case quantitative evaluation benchmark (`eval/run_eval.py`) comparing RoutineMatch AI against a Naive Baseline.

## 4. Verification & Evaluation-Driven Iteration
- Ran `pytest -v`: **14 / 14 tests passed** (catalog, retriever, compatibility, optimizer, FastAPI API).
- First `python -m eval.run_eval` run across 20 benchmark profiles exposed two genuine flaws:
  1. `case-04` (fragrance-sensitive dry skin + damaged hair + custom owned Retinol) scored 40% goal recall because the catalog lacked fragrance-free haircare repair options and custom owned actives weren't credited in the metric.
  2. `case-05` stacked hydrating items while leaving `brightening` uncovered due to independent per-slot DP scoring.
- Fixed both: expanded `data/products.json` from 72 -> 76 real products (adding fragrance-free hair repair & budget SA acne wash), added `_improve_goal_coverage` set-cover refinement in `app/ai/optimizer.py`, and credited custom owned actives in `eval/run_eval.py`.
- Re-ran verification: **14 / 14 tests passed**, and Goal Coverage Recall improved from **93.1% -> 99.0%** (+35.7% over Naive Baseline), with **100.0%** Budget Compliance, Catalog Grounding, Profile & Avoidance Precision, Ingredient Safety, Owned-Product Reuse, and Budget-Shift Adaptation.

## 5. Key Engineering Lessons Logged in `DECISIONS.md`
- Caught and resolved the classic DP independence pitfall where Retinol + Glycolic Acid could co-occur when both scored high for `anti_aging` + `brightening`.
- Used quantitative evaluation to identify and fix real catalog & algorithm blind spots immediately at MVP stage.
- Ensured strict catalog grounding and arithmetic invariants so even when LLM mode is active, no product names, IDs, or prices can be hallucinated outside `data/products.json`.
