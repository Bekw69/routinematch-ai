# RoutineMatch AI — Personalized Skincare & Haircare on a Budget

People often struggle to find skincare and haircare products that genuinely suit their skin/hair needs, layer safely together, and fit a realistic budget. **RoutineMatch AI** searches a curated 76-product catalog, accounts for products you already own (`$0` spend + cross-ingredient checks), avoids conflicting actives, and dynamically re-optimizes your personalized AM / PM / Hair routine whenever your budget changes.

> **Narxoz University — Final Project (MVP)**  
> **Team**: Kadylbek Beknazar (`S23070076`) · Bektassuly Daulet (`S23070511`) · Togyzbay Rauan

---

## Core Features

1. **Hybrid Semantic RAG Search (`app/ai/retriever.py`)**
   - Combines Word (1–2 gram) and Character (3–5 gram) TF-IDF semantic cosine similarity with dermatological/trichological symptom expansion (e.g., *"red flaky patches near nose"*, *"bleached snapping curls"*) and structured skin/hair/goal scoring.
   - Strictly enforces explicit and text-inferred avoidances (`fragrance_sensitive`, `pregnancy_unsafe`, `sulfate_sensitive`, `fungal_acne`, `silicone_free`, `alcohol_sensitive`).

2. **Ingredient Conflict & Synergy Engine (`app/ai/compatibility.py`)**
   - Audits both newly recommended and already-owned products using `data/ingredient_rules.json`.
   - Detects high-risk clashes (Retinol + Glycolic/Salicylic Acid, Retinol + Benzoyl Peroxide, Vitamin C + Benzoyl Peroxide, Sulfates + Keratin) while respecting AM vs. PM separation and rewarding beneficial synergies (Vitamin C + SPF, Retinol + Ceramides, BHA + Niacinamide).

3. **Exact Dynamic Programming Budget Optimizer (`app/ai/optimizer.py`)**
   - Models routine assembly as a **Multiple-Choice Knapsack Problem (MCKP)** quantized in `$0.50` increments so `total_new_spend <= budget_usd` is guaranteed.
   - Protects core daily essentials before optional add-ons, repairs pairwise ingredient conflicts, refines routine-wide goal coverage, and produces slot-by-slot **Budget Change Diffs** whenever the user adjusts the live budget slider.

4. **Already-Owned Pantry Integration (`app/catalog.py`)**
   - Supports picking products from the 76-item catalog OR typing any custom product name (e.g., `"La Roche-Posay Retinol B3 Night Serum"`).
   - Infers routine slot and active ingredients automatically, reuses owned slots at `$0`, directs remaining budget toward missing gaps, and prevents recommending actives that clash with what you already own.

5. **Tool-Using Agent Loop + Inspectable Trace (`app/ai/agent.py`)**
   - Orchestrates 4 explicit tools (`analyze_owned_products`, `search_catalog`, `optimize_routine_budget`, `check_ingredient_interactions`) with full execution trace timing visible in the UI.
   - Works **out-of-the-box with zero API keys** in Local Hybrid RAG + MCKP Mode, and seamlessly upgrades to live OpenAI-compatible LLM tool-calling (OpenRouter, OpenAI, Gemini, Groq, or Ollama) when `LLM_API_KEY` is configured in `.env`.

---

## Quickstart (Clean Machine)

### Requirements
- Python **3.11+** (tested on Python 3.13)

### 1. Clone & Set Up Virtual Environment
```bash
git clone https://github.com/Bekw69/routinematch-ai.git
cd routinematch-ai

# Windows (PowerShell)
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt

# macOS / Linux
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

### 2. Optional: Enable Live LLM Tool-Calling
RoutineMatch AI runs completely offline by default (`Local Hybrid RAG + MCKP`). To enable live LLM tool-calling via OpenRouter, OpenAI, Gemini, Groq, or Ollama:
```bash
cp .env.example .env
# Edit .env and set LLM_BASE_URL, LLM_API_KEY, and LLM_MODEL
# NEVER commit .env to git!
```

### 3. Run the Web Application
```bash
python run.py
```
Open **[http://127.0.0.1:8000](http://127.0.0.1:8000)** in your browser.
- Try the **1-click Quick Demo Profiles** on the left sidebar.
- Toggle currency between **USD ($)** and **KZT (₸)** in the top bar.
- Drag the **Live Budget Re-Optimizer** slider to inspect instant MCKP swaps and diffs.
- Open **Inspect AI Agent Tool Execution Trace** at the bottom to view every tool invocation.

---

## Tests & AI Evaluation Benchmark

Run the automated test suite (14 unit & API integration tests):
```bash
pytest -v
```

Run the 20-profile quantitative evaluation comparing **Naive Baseline** vs. **RoutineMatch AI** (writes full per-case diagnostics to [`eval/results.md`](eval/results.md)):
```bash
python -m eval.run_eval
```

### Latest Evaluation Summary (20 Benchmark Profiles)

| Metric | Naive Baseline | RoutineMatch AI | Improvement |
|---|---:|---:|---:|
| Budget Compliance Rate | 100.0% | **100.0%** | +0.0% |
| Catalog Grounding Rate | 100.0% | **100.0%** | +0.0% |
| Profile & Avoidance Precision | 85.0% | **100.0%** | **+15.0%** |
| Goal Coverage Recall | 63.3% | **99.0%** | **+35.7%** |
| Ingredient Safety Rate (0 High Conflicts) | 90.0% | **100.0%** | **+10.0%** |
| Owned-Product Integration Rate ($0 Reuse) | 0.0% | **100.0%** | **+100.0%** |
| Budget-Shift Adaptation Rate | 100.0% | **100.0%** | +0.0% |

---

## Repository Structure

```text
routinematch-ai/
├── PLAN.md              # Architecture, MVP scope, evaluation plan & team split (written before code)
├── AGENTS.md            # Coding-agent invariants and verification workflow
├── DECISIONS.md         # Engineering decisions & agent mistakes caught and fixed
├── REFLECTION.md        # Agentic development reflection (WIP for v1.0)
├── agent-logs/          # Key coding-agent session logs
├── data/
│   ├── products.json          # Curated catalog of 76 skincare & haircare products
│   └── ingredient_rules.json  # Ingredient conflict, synergy & avoidance knowledge graph
├── app/
│   ├── config.py        # Environment-variable settings (zero hardcoded secrets)
│   ├── models.py        # Pydantic request/response schemas
│   ├── catalog.py       # Catalog loader & catalog/custom owned-product resolver
│   ├── main.py          # FastAPI REST API + static SPA hosting
│   └── ai/
│       ├── retriever.py       # Hybrid TF-IDF Semantic RAG + structured scoring
│       ├── compatibility.py   # Ingredient conflict & synergy engine
│       ├── optimizer.py       # Exact DP MCKP budget solver & budget-diff generator
│       └── agent.py           # 4-tool agent orchestrator (LLM tool loop + local fallback)
├── frontend/            # Dependency-free responsive SPA (HTML5, CSS3, ES6)
├── tests/               # pytest unit & end-to-end API tests
├── eval/                # 20-case benchmark dataset, runner & markdown report
├── requirements.txt     # Pinned Python dependencies
├── .env.example         # Safe environment variable template
└── run.py               # Single-command server launcher
```

---

## Open-Source Components & Attribution
- [FastAPI](https://fastapi.tiangolo.com/) & [Uvicorn](https://www.uvicorn.org/) — REST API & ASGI server
- [Pydantic](https://docs.pydantic.dev/) — Schema validation & settings management
- [scikit-learn](https://scikit-learn.org/) & [NumPy](https://numpy.org/) — Word + character TF-IDF semantic retrieval
- [HTTPX](https://www.python-httpx.org/) — OpenAI-compatible LLM HTTP client
- [pytest](https://docs.pytest.org/) — Automated test suite
- Product catalog (`data/products.json`) and ingredient interaction graph (`data/ingredient_rules.json`) were curated by the team for educational demonstration; prices represent approximate retail benchmarks and RoutineMatch AI is not medical advice.
