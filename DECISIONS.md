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

## Decision 8: Verified Product Cards, Assortment Expansion, Soft Gender & Real Local LLM Chat (v0.3)
- **Date**: 2026-12-06 (Catalog, Personalization & Live LLM Upgrade)
- **Context**: To let users genuinely recognize and buy recommended products, fill everyday grooming/styling/foot/makeup-removal gaps across budget tiers, add personal profile identity, and connect a real generative model in chat without losing safety or speed.
- **Decisions Implemented**:
  1. **Assortment Expansion Across Budgets (109 → 131 products, 7 domains / 25 categories)**: Added budget/mid/higher choices for shaving prep (`shaving_prep`), aftershave (`aftershave`), beard care (`beard_care`), heat protection (`heat_protectant`), hair styling (`hair_styling`), foot care (`foot_care`), and makeup removal (`makeup_remover`).
  2. **Honest Product Cards & Strict Photo/Link Audit**: Every product carries `variant_label`, `size_ml`, `store_name`, `product_url`, `link_type` (`direct_product` vs `store_search`), and locally cached Open Beauty Facts packaging photography (`frontend/images/products/*.jpg`). After an end-to-end visual + barcode metadata audit caught 20 variant/crowd-photo mismatches (e.g., wrong cap color, foam cleanser tube instead of balm jar, SPF50 vs non-SPF), 19 unverified images were removed in favor of an honest `Фото уточняется` placeholder (leaving 67 strictly matched packaging photos) and 40 flagship items carry verified direct `goldapple.kz`/`kaspi.kz` SKU links while the rest link transparently to exact Kaspi.kz search queries.
  3. **Gender & Independent Habits Without Excluding Unisex**: Added optional `gender` (`unspecified` default), separate `shaving_habit`, `has_beard`, and `uses_makeup` profile fields. `retriever.py` applies only soft tiebreak weighting to gender-targeted items and NEVER excludes `unisex` products.
  4. **Visual Filterable Catalog & Profile Identity**: Upgraded the contextual catalog modal into a visual card grid backed by server-side `/api/catalog` filtering (search, category, brand, max price, sort), exact result count, and `Показать ещё` pagination. Added SQLite-migrated `display_name` + `avatar_data_url` with an interactive 1:1 canvas avatar cropper (drag, zoom, replace, delete, initials fallback) and a distinct botanical SVG avatar for RoutineMatch AI in chat.
  5. **Real LLM Chat via Local Ollama (`qwen2.5:3b`) + Cloud OpenAI-Compatible API**: `app/config.py` automatically detects local Ollama when `LLM_API_KEY` is unset (and supports `.env` cloud keys first). Routine assembly stays sub-50ms deterministic while chat uses the live LLM grounded in compact profile/routine/shelf/catalog context, keeping verified `ChatProposal` previews requiring explicit «Применить» confirmation. Also caught and fixed a percentage-parsing bug (`"дешевле на 25%"` previously parsed `25` as 25 KZT) and synced live catalog image metadata onto saved SQLite routines so audited photo updates never 404.

## Decision 9: Personal Accounts (3 Profile Modes), Bath Tools Expansion & Conversational Chat Builder (v0.4)
- **Date**: 2026-12-16 (Personal Accounts & Full Care Assistant)
- **Context**: Moving from anonymous browser workspaces to real personal use required registration/authentication, explicit profile-mode choice at signup (`Мужской` / `Женский` / `Индивидуальный`), everyday bath accessories (`мочалки`, щётки для душа), and the ability to assemble/update an entire routine or check missing essentials directly via AI chat.
- **Decisions Implemented**:
  1. **Zero-Dependency Local Account Auth (`app/auth.py`, `app/storage.py`)**: Implemented SQLite `users` + `sessions` tables using Python stdlib `PBKDF2-HMAC-SHA256` (260,000 iterations + random 16-byte salt) and SHA-256 hashed opaque Bearer tokens (`rm_*`). Authenticated requests bind transparently to each user's isolated `acct-usr-*` workspace while keeping guest `X-Workspace-Id` compatibility for clean demos and automated tests.
  2. **Three Registration Profile Variants (`Мужской` / `Женский` / `Индивидуальный`)**: Choosing a mode pre-populates relevant starter categories (e.g. `grooming` for male, open customization for individual) without ever excluding universal/unisex items, and can be switched anytime in Profile via `PATCH /api/auth/profile-mode`.
  3. **Bath Accessories & Everyday Catalog Expansion (131 → 138 products, 26 subcategories)**: Added `bath_tools` (`Мочалка / щётка для тела`) with 5 shower sponges/silicone scrubbers/back brushes plus affordable everyday hand cream and shower gel entries with marketplace links (`Kaspi.kz` / `Золотое Яблоко`).
  4. **Chat-Driven Routine Assembly & Gap Advisor (`app/ai/assistant.py`)**: Added structured RU/EN extraction from free-text chat messages (skin/hair/body needs, budget including shorthand like `25 тыс` / `20к`, avoidances, desired categories) + `build_routine` proposal action and a `"чего не хватает?"` gap analyzer with actionable advice. Even when a user skips the 4-step wizard and writes directly in chat, the assistant runs the real Hybrid RAG + Compatibility + DP MCKP optimizer and requires explicit «Применить» confirmation before saving.
  5. **Test Bug Caught**: Patching `settings.resolve_chat_llm` directly on the Pydantic `BaseSettings` instance raised `AttributeError` during mock teardown; switched to class-level `patch("app.config.Settings.resolve_chat_llm", ...)` and verified all 32 tests + 20-case eval benchmark pass.

## 2026-12-16 · Personal care v0.5

- Reserve the acct- namespace for authenticated sessions. Reject stale authorization instead of writing guest data. Rotate passwords and revoke all sessions in one SQLite transaction.
- Close SQLite connections after commit or rollback. A Windows smoke test initially left a temporary database locked.
- Parse monetary amounts before incidental age and SPF numbers. Preserve low and zero budgets. Avoid offering unaffordable additions.
- Use catalog IDs for links in chat previews. Filter direct listings before pagination. Store search results remain labelled separately.


## Guest isolation, spending limits and local chat

- Require a workspace or valid account session for persisted data. Anonymous generation and rebalance stay stateless. Guests must keep their workspace IDs private.
- Restrict login attempts per login and client IP within a single process. A multi-worker deployment will need a shared limiter.
- Keep sparse budget states in cents. Half-dollar rounding could push a plan above a percentage-based target.
- Deliver complete sentences from Ollama via NDJSON. Proposals and totals come from the server, with explicit approval before applying them. Cloud and catalog-only modes return the final event without incremental output.

## 2026-12-20 · Catalog growth, budget priorities and interface polish

- Add 63 Kaspi.kz listings (139 to 202 products, 45 to 113 direct links). Names, volumes, prices and stated ingredients were read from the store pages on 2026-12-20. Prices are rounded up to 50 KZT, which also keeps the budget solver's state space small.
- Refresh seven older prices. Three The Ordinary items were listed at less than half of the current store price, so plans looked cheaper than they were.
- Tag shampoos as containing sulfates when the composition on the page says so, and conservatively for Elseve and Fructis shampoos whose pages omit the full list. New items have no photos: store images are not ours to copy.
- Cover budget steps by tier: essentials, supporting steps, extras. Equal weights previously let a deodorant and a lip balm displace sunscreen at 15 000 KZT.
- Require a stated concern for ketoconazole, zinc pyrithione, benzoyl peroxide and salicylic acid. A larger budget used to select a ketoconazole shampoo for an empty questionnaire.
- Serve the interface with `Cache-Control: no-cache` and ETag. Browsers were showing an outdated version after an update.

## 2026-12-20 · Interface 3.0

- Replace the beige and green card layout with a white page where only products carry colour. The earlier polish kept the same structure, and the project owner saw no real difference.
- Draw packaging as inline SVG from category, volume and name. Most catalog items have no photo we may use, and mixed user photos made lists look uneven. The drawings show the product type and do not imitate real packs.
- Ship Onest (OFL) with the app instead of loading it from a font CDN, so the interface works offline and sends no requests to third parties.
- Open on a start screen with a sample shelf instead of the questionnaire, so a new user sees the result first.

## 2026-12-20 · New name and a quieter interface

- Rename the product to Kutim, from the Kazakh "күтім" (care). The Latin spelling is used because the bundled font has no Kazakh letters. The repository, Python classes, environment variables, database file and browser storage keys keep the old name, so saved data and setup instructions still work.
- Remove repeated and secondary elements: the currency switch, footer, badges, group totals, row lines, duplicate "Skip" button, "not specified" rows and photo insets. Currency, the exchange-rate note and diagnostics moved to the profile.
- Keep incompatibility and budget warnings visible. Notes about conflicts that are already solved moved into a collapsed section.

## 2026-12-20 · Rename to iCare

- Rename the user-facing product name from Kutim to **iCare** across the interface (`index.html`, `styles.css`, `app.js`), FastAPI metadata, agent system prompt, launcher scripts (`run.py`, `start.bat`), docs (`README.md`, `DESIGN.md`), and API smoke test (`tests/test_api.py`). Internal repository/package names, database path, and browser storage keys remain unchanged to preserve existing local accounts and saved routines.

## Local product photos

Catalog records require a local photo and source. Two legacy bath accessories use explicitly labelled examples because exact photos could not be confirmed. Manual shelf items and questionnaire categories retain their drawings.

## 2026-12-20 · MyselfCare, the shelf cabinet, stores and sharing

- Rename the product to MyselfCare. MyCare was the first choice, but a U.S. registration for MYCARE APP exists (Reg. 7766392, MedCare Link LLC). A web search found no brand or app called MyselfCare. This was a search, not a legal trademark check.
- Show products on a drawn wooden cabinet divided into nine care zones. Teeth and nails became separate domains with their own questions and slots. Toothbrush and toothpaste count as essentials when the teeth zone is selected.
- Let the user pick stores. An empty list means any store. The plan never falls back to another store; a step without a match is named instead, separately from the budget warning.
- Share a profile through a random, revocable token on a read-only page. Budget, login, notes and ingredient restrictions are never returned. Questionnaire answers are hidden until the user turns them on.
- Add 50 listings with prices read from kaspi.kz and goldapple.kz listing pages. Gold Apple started a device check while we were reading, so we stopped. Its nail polish, remover and deodorants are therefore missing.
- Remove 19 photos: 18 carried another store's watermark, two of them also showed the wrong product, and one more did not match its listing. This replaces the earlier rule that every record needs a local photo. Records without one use a drawing.

## 2026-12-20 · Daily use: tracker, run-out forecast, analogues, spending, memory

- Spell the name MySelfCare, as the project owner decided after comparing other options.
- Build the five features that work on data we already have. Photo recognition, live price comparison and a skin diary wait: the local model cannot read images, and stores do not offer their prices for automatic use.
- Base the tracker on the shelf, not on the plan, because nobody can use a product they have not bought. Keep a finished morning or evening as its own record, so later shelf changes do not rewrite the streak.
- Forecast from the opening date and the supply in days. A day without any mark counts as ordinary use; on tracked days a daily product counts as often as it was marked. Otherwise a person who forgets the tracker would see products that never end.
- Compare analogues by cost per month, not by pack price. For active categories require a shared ingredient. The first version offered retinol instead of vitamin C because both target skin tone; strong actives and weaker SPF are now excluded.
- Store the price really paid in purchases, separate from the catalog price.
- Treat an allergy as a hard exclusion and a dislike as a taste. When a phrase is ambiguous, exclude more rather than less. Always say that catalog records hold key ingredients only.
- Let the assistant offer to remember something, but save it only after approval, like any other change.
- Move share links to the account when a guest registers. They used to point at the abandoned guest workspace.

## 2026-12-20 · Women's and men's products, scanning, ingredients, prices, weather, diary

- Replace the soft gender weight with a filter. A women's plan could hold beard oil, because the weight only moved scores and almost every shaving product in the catalog was made for men. Unisex products always stay, and "All" hides nothing.
- Keep one setting for the questionnaire, the profile and the account. Changing it rebuilds the plan and drops pins that no longer fit. Old plans are repaired on the next visit. The answer about a beard is kept but ignored for women's products.
- Add razors and hair removal as steps, and 26 listings read from Kaspi.kz on 2026-12-20, so the shaving zone works for everyone. New listings have no photos. Remove one photo that showed the men's version of a women's deodorant.
- Read a barcode locally with zxing-cpp and look it up in Open Beauty Facts. Use a vision model only when one is installed. Both give a name that the user confirms.
- Explain ingredients from our own dictionary, not from a language model, so the text is the same every time and unknown names stay unknown.
- Do not collect prices from stores automatically: Gold Apple answered with a device check, and scraping may break store rules. Compare the catalog price, purchases and prices the user wrote down.
- Send only the coordinates of the chosen city to Open-Meteo. Do not ask for the location.
- Keep diary photos in the local database, shrink them in the browser and never show them on the shared page. Suggest a dermatologist when redness or itching repeats, and make no diagnosis.

## 2026-12-20 · Savings, questions to the assistant, navigation, privacy

- Take the "up to" sum from the same list that the user opens. The summary used the first analogue, the most alike one, so YSL Libre promised $2.29 a month while Invictus in its list saved $12.49. The list now always contains the analogue that saves the most. 88 of 235 catalog products with analogues were affected.
- Separate questions from requests before any branch that can propose a change (`app/ai/intent.py`). The old rule looked for "эконом" anywhere and cut the budget, so a question about the formula produced an offer. A command in the same message still wins.
- Answer money questions from code. A 3B model invents numbers, and the stream filter removes sentences with digits.
- Use 25% when the user asks for a cheaper plan without a sum, and say so in the answer. The code used 0.72 while its comment said 25%. "Увеличь бюджет на 20%" used to lower the budget and "снизь на 10 000 ₸" used to set it to 10 000 ₸; both are fixed. "Бюджет" refers to the limit, "дешевле" to the current cost of the plan.
- Give sections addresses and restore the scroll position ourselves. Positions stay in `sessionStorage` of the tab.
- Turn on `secure_delete`. A deleted diary photo stayed readable in the free space of the database file.
- Check that an uploaded picture is a picture, limit its pixels before unpacking, and send private answers with `no-store`.
- Reload the page after logout, so plans, notes and photos of the previous person leave the memory of the tab.
- Do not move sessions to cookies, change CORS or add CSP yet. These change how people sign in, so they wait for a decision in `NEXT_STEPS.md`.

## Personal chat actions and memory

The assistant can propose changes to the current workspace. Gemini maps explicit questionnaire edits to allowed options. The backend resolves product references against the local catalog and validates the stored proposal on confirmation. SQLite serializes confirmation and rolls back partial writes. Wishlist items stay separate from owned products.

The cloud chat receives up to 40 recent messages with at most 1,000 characters each, plus selected profile context. The app looks up older product references locally by workspace. Clearing chat removes those references. Confirmed preferences, shelf status and purchases have their own lifetimes.

## Themes and three languages

- Russian stays the language of server texts and saved data. The browser translates a text when it shows it, so old plans and chats follow the language switch and the database needs no migration.
- A phrase is its own key. Server texts with numbers and names are matched against patterns from the dictionaries. Product names, brands and the words of the user are never translated.
- English and Kazakh chat requests are rewritten in the words of the Russian rules (`app/ai/lexicon.py`) instead of keeping three copies of the rules. The chat and the profile keep the original text.
- A model is asked to answer in the language of the interface (`X-Language`). Its replies are stored as written and are not translated later.
- If the cloud model is down or out of quota, the chat shows the local answer instead of an error.

## Budget, price level, catalog questions

- The budget is a limit, not a target. Plans take the products that suit best; price only decides between products that suit about equally. When most of the budget is left, the plan says so.
- A price level (economy, balanced, premium) changes that tie-break only, by at most 8 points of a 0–100 match, so a better-suited product always wins.
- A product marked for other skin or hair types is used only when nothing made for this type fits the budget.
- Questions about what the catalog has ("men's perfumes for winter", "is there toothpaste?") are answered from the catalog with product cards (`app/ai/catalog_answers.py`). A follow-up such as "and for summer?" keeps the topic. The cloud model no longer sees the words "passed selection" in its instructions.
- Perfume data (gender, families, main notes, strength, occasions) was checked by hand for all 80 perfumes. Notes are left empty where they were not certain.

## 2026-12-21 · Permanent bookmarkable landing page & right-aligned header focus

- Separate the start landing screen (`#view-home` at `/`) from the routine dashboard (`#view-routine` at `#routine`) and keep `homeView()` returning `"home"`. Registration and login no longer replace the landing page or redirect away from it, so users can bookmark `/` and always return to the original landing UI.
- Add a clean empty state (`#routine-empty`) in `#view-routine` when the user opens «План» before completing the questionnaire.
- Reorganize the desktop header so `Ассистент`, `Профиль` (with compact user avatar when signed in), and `Войти` sit grouped on the right side next to each other, keeping user focus near the login/profile area while preserving the 5-tab thumb navigation bar on mobile (`<= 768px`).
- Convert «Скоро закончится» (`#today-ends`) and «Список средств» (`#routine-cards-grid`) into horizontal card sliders with snap scrolling and arrow controls, while keeping «Моя полка» and all wooden shelf cabinets untouched. Cap each category block in «Список средств» to 3 visible cards followed by a «Больше» card that opens Search pre-filtered to that category.
- Convert «Ассистент» into a right-side slide-over drawer (`max-width: 25vw` on desktop) so users can chat alongside their plan/shelf without leaving the page.
- Add a header product Search button with a top-down animated dropdown panel and a dedicated animated `#search` web page backed by `GET /api/products/search`, synchronized live with the user's SQLite shelf, wishlist, custom products, routine plan, and memory/allergy entries.
- Integrate Jira Cloud REST API v3 (`app/jira.py`, `scripts/sync_jira.py`, `jira/backlog.csv`, `JIRA_SETUP.md`) for both team sprint tracking and in-app bug/catalog reporting (`POST /api/feedback`, `GET /api/jira/board`). All tickets persist first in SQLite (`feedback_issues`) so tests and clean-machine demos stay 100% offline-compatible when `JIRA_*` env vars are unset.

## Skin tone and phototype from a selfie

- The selfie is read in the browser (`frontend/selfie.js`). The picture is never sent or stored: only the tone, the answer, the phototype and where it came from reach the server (`PUT /api/workspace/phototype`).
- The tone comes from the colour of the central oval of the photo (skin mask in YCbCr, median CIELAB, ITA° bands). There is no face detection: the photo must show the face close up in the middle. Photos without skin there, too dark or too bright are refused with a hint.
- A photo shows the tone, not how skin reacts to the sun, so one tap answers that. The phototype is a table of tone and answer. Without the answer the photo type is used and leans to more protection.
- Phototype I–II gets only sunscreens with SPF 50 or more, and a reason that says to reapply. If the person's own sunscreen is weaker, the plan says so. Darker phototypes get a reason about marks after breakouts.
- Accuracy is not measured. Camera white balance, light and makeup change the colour, so the result is a starting point that the person can change or delete in the profile. We do not infer skin type, conditions, ethnicity or age from the photo.
