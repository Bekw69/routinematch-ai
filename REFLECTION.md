# REFLECTION.md — Agentic Development Reflection (WIP — Finalize Before v1.0)

> **Status**: Initial MVP draft created at project kickoff. All three group members (`Kadylbek Beknazar`, `Bektassuly Daulet`, `Togyzbay Rauan`) will expand this reflection to 1–2 full pages with individual experiences before the `v1.0` code freeze.

## 1. What We Delegated to the Agentic Tool
- **Initial Scaffolding & Architecture Prototyping**: Used Antigravity CLI to turn our project proposal into `PLAN.md`, `AGENTS.md`, modular Python architecture, curated product dataset schema, and automated evaluation harness.
- **Algorithm Implementation**: Delegated initial implementations of the TF-IDF hybrid semantic retriever, DP Multiple-Choice Knapsack budget solver, and OpenAI-compatible tool-calling loop, then reviewed and tested every edge case.
- **Frontend Implementation & Styling**: Delegated the responsive HTML/CSS/JS SPA (profile builder, owned pantry, live budget slider with diff panel, AI trace inspector).

## 2. Where the Agent Helped Most
- Rapidly generating a structured, clinically plausible 72-product catalog with consistent ingredient tags and realistic pricing.
- Wiring automated unit tests and a 20-case baseline-vs-AI evaluation suite alongside the MVP so we had measurable metrics from day one.

## 3. Where the Agent Needed Human Guidance / Correction
- **Ingredient Conflicts in Dynamic Programming**: Standard MCKP assumes independent slot utilities, which misses pairwise ingredient conflicts (e.g., Retinol + AHA/BHA). We required explicit conflict-aware pruning and repair passes plus unit tests verifying owned-product conflict detection.
- **Clean-Machine Offline Reproducibility**: Ensuring the tool-using agent supports live LLM APIs (OpenRouter/OpenAI/Gemini/Ollama) *without* breaking grading on machines that have no API keys set.
- *(Team members: add specific bugs, wrong assumptions, and debugging stories from weeks 2–5 here!)*

## 4. What We Would Do Differently Next Time
- *(To be completed collectively after Checkpoint → v1.0 iterations, including reflections on model limits, prompt specificity, and team git workflow.)*

## 5. Individual Tool Reflections
- **Kadylbek Beknazar (S23070076)**: *(Add personal reflection before v1.0)*
- **Bektassuly Daulet (S23070511)**: *(Add personal reflection before v1.0)*
- **Togyzbay Rauan**: *(Add personal reflection before v1.0)*
