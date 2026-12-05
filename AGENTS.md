# AGENTS.md — Coding Agent Instructions for RoutineMatch AI

This file defines rules, architecture boundaries, and verification steps for any agentic coding tool (Antigravity CLI, Claude Code, Cursor, Codex, OpenCode, etc.) working on **RoutineMatch AI**.

## 1. Project Context
- **Product**: RoutineMatch AI — personalized skincare & haircare routine builder on a budget, accounting for owned products and dynamically adjusting when budget changes.
- **Stack**: Python 3.11+ (FastAPI, Pydantic, scikit-learn, httpx, pytest) + Vanilla HTML/CSS/ES6 frontend served by FastAPI.
- **Working Entry Point**: `python run.py` (serves both API and UI at `http://127.0.0.1:8000`).

## 2. Hard Invariants (Never Violate)
1. **Zero Secrets in Git**: Never write API keys, tokens, or passwords into any tracked file or test fixture. Always load from environment variables via `app/config.py`.
2. **Catalog Grounding**: Every recommended product MUST exist in `data/products.json` with its exact `id` and `price_usd`. Never allow an LLM response to invent product names or prices.
3. **Budget Invariant**: `total_new_spend_usd` MUST ALWAYS be `<= user_profile.budget_usd` (unless budget is literally lower than the single cheapest core product, in which case return an explicit warning and spend `<= budget_usd`).
4. **Owned-Product Invariant**: Products the user already owns MUST cost `$0` toward the new budget, occupy their routine slot (unless user explicitly opts to replace them), and participate in ingredient conflict/synergy checks.
5. **Safety Invariant**: Respect hard avoidance flags (`fragrance_sensitive`, `sulfate_sensitive`, `pregnancy_unsafe`, `fungal_acne`). Never recommend retinoids when `pregnancy_unsafe` avoidance is active.
6. **Offline Clean-Machine Compatibility**: All unit tests (`pytest`) and the evaluation benchmark (`python -m eval.run_eval`) MUST pass without requiring paid API keys.

## 3. Code Organization Rules
- Keep business logic modular under `app/ai/`:
  - `retriever.py`: Hybrid Semantic RAG (TF-IDF + structured scoring).
  - `compatibility.py`: Ingredient rules, conflict/synergy checks, owned product parser.
  - `optimizer.py`: Exact DP Multiple-Choice Knapsack budget solver & budget diff generator.
  - `agent.py`: Tool-using agent orchestrator (LLM tool loop + local fallback) and trace recorder.
- Keep `app/main.py` thin: request validation, dependency wiring, HTTP responses, static file serving.
- Keep frontend assets in `frontend/` dependency-free (no Node build step required to run the MVP).

## 4. Verification Checklist Before Every Commit
Run these commands and confirm all pass:
```bash
pytest -v
python -m eval.run_eval
```
Check `git status` and `git diff` to ensure no `.env`, credentials, or temporary files are staged.

## 5. Collaboration & Course Documentation
- Log major architectural choices and any agent mistakes/corrections in `DECISIONS.md`.
- Save key coding-agent session transcripts/summaries in `agent-logs/`.
- Every team member must author meaningful commits in their area of ownership and be able to explain every line they merge.
