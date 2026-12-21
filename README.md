# MySelfCare — Персональный помощник по уходу и косметике в рамках бюджета

**MySelfCare** (раньше проект назывался RoutineMatch AI, Kutim и iCare) помогает подобрать понятную рутину по уходу и косметике в рамках выбранного бюджета, учитывает уже имеющиеся средства на «Моей полке» (без повторных трат), позволяет точечно заменять отдельные позиции, обсуждать изменения с ассистентом и сохранять всё состояние локально между перезапусками.

> **Narxoz University — Final Project**  
> **Team**: Kadylbek Beknazar (`S23070076`) · Bektassuly Daulet (`S23070511`) · Togyzbay Rauan

---

## Основные возможности

1. **Личные аккаунты, пошаговая анкета, выбор профиля и 9 зон ухода (`data/products.json` — 305 позиций, 35 подкатегорий)**
   - **Регистрация и вход (`app/auth.py`, `app/storage.py`)**: личный кабинет с хэшированием паролей (`PBKDF2-HMAC-SHA256`), сессионными токенами, выходом и выбором при регистрации, какие средства показывать: женские, мужские или все.
   - **Лицо** (включая снятие макияжа), **Волосы и кожа головы** (включая термозащиту и укладку), **Тело** (включая мочалки и щётки для душа `bath_tools`), **Руки, губы и ноги**, **Бритьё и борода**, **Зубы**, **Ногти**, а также необязательные категории **Парфюмерия** и **Декоративная косметика**.
   - **Какие средства показывать**: «Женские и унисекс», «Мужские и унисекс» или «Все». Средства для другого пола не попадают в план, замены и каталог. Унисекс остаётся всегда. Настройка одна для анкеты, профиля и аккаунта, план после неё пересобирается. Анкета не спрашивает о бороде, если выбраны женские средства.
   - Три уровня сложности: **минимальная**, **стандартная** и **расширенная** рутина; вопросы показываются только по выбранным категориям с опциями «Не знаю» и «Пропустить».

2. **Полноценные карточки товаров и визуальный каталог (`GET /api/catalog`)**
   - В разделе «План» нажмите «Скопировать покупки». Список включает цены и ссылки для новых покупок, а также итог в выбранной валюте.
   - Фильтр «Только со ссылкой на страницу товара» исключает страницы поиска. Наличие, продавца и текущую цену проверяйте на сайте магазина.
   - Цены новых позиций сверены с Kaspi.kz и goldapple.kz 20 декабря 2026 года и округлены вверх до 50 ₸.
   - При нехватке бюджета подбор сначала закрывает очищение, крем, SPF, шампунь и гель для душа. Лечебные средства предлагаются, только если проблема указана в анкете.
   - **Выбор магазинов**: Kaspi.kz, Золотое Яблоко или оба. План строится только из выбранных магазинов. Если там нет нужного средства, план называет пропущенный шаг.
   - Фотографии хранятся локально в `frontend/images/products/`. Источник указан в `image_source` или `obf_url`. Для двух аксессуаров с неподтверждённой упаковкой стоит пометка «Пример формы». Средства без чистой фотографии показаны рисунком. Карточка ведёт к товару или его поиску в магазине.
   - Визуальный каталог с сеткой карточек, поиском, фильтрами по категории, бренду и максимальной цене, счётчиком найденных позиций и пагинацией **«Показать ещё»**.

3. **Точное распознавание средств, «Полка» с зонами и профиль с аватаром (`app/catalog.py`, `app/storage.py`)**
   - Точное совпадение, выбор из кандидатов при неоднозначности и ручное подтверждение категории для неизвестных средств (без автоподстановки в сыворотки и без выдумывания состава).
   - Статусы полки: `Уже есть (использую)`, `Хочу купить`, `Закончился`, `Не подошёл` (исключается из повторных рекомендаций), даты открытия, PAO, заметки и локальное сохранение в SQLite (`data/routinematch.db`, изолировано по `X-Workspace-Id`).
   - Полка выглядит как деревянный шкафчик: средства стоят по зонам, в пустую зону средство добавляется кнопкой «+» (`frontend/cabinet.js`).
   - **Поделиться профилем**: ссылка `/u/<код>` открывает страницу только для чтения, её можно отключить. Пользователь сам выбирает, показывать ли полку, план и ответы анкеты. Бюджет, логин, заметки и ограничения по составу не передаются. Пока приложение запущено локально, ссылка открывается только на этом компьютере; для друзей есть картинка полки.
   - Персональный профиль с именем, строкой «О себе» и загрузкой фото с интерактивной 1:1 обрезкой (перетаскивание, зум), заменой и удалением (по умолчанию — инициалы), а также узнаваемый аватар ассистента в чате.

4. **Подбор с учётом бюджета, совместимости и точечных замен (`app/ai/`)**
   - Гибридный семантический поиск (`retriever.py`), граф конфликтов и синергий активов (`compatibility.py`) с явной пометкой, когда состав средства не указан, и точный DP-оптимизатор бюджета (`optimizer.py`) с поддержкой закреплённых средств (`pinned_slots`) и одиночной замены без перестройки всего набора.
   - Единая валюта во всём приложении (`₸ KZT` по умолчанию и `$ USD`) с явным раскрытием ориентировочного демо-курса (`app/currency.py`) и честным отображением неполного набора при нехватке бюджета.

5. **Живая ИИ-модель в чате с подбором набора, анализом пробелов и советами (`app/ai/assistant.py`)**
   - Поддерживает как облачные OpenAI-совместимые модели (`.env`), так и автоопределяемую локальную модель **Ollama (`qwen2.5:3b`)** с опорой на профиль, текущую рутину, полку и каталог.
   - Умеет собирать или обновлять полный набор прямо из переписки по вашим данным и бюджету, анализировать «чего не хватает?», давать советы по уходу и применять изменения только после нажатия **«Применить»**.

6. **Раздел «Сегодня» (`app/care.py`, `frontend/today.js`)**
   - **Трекер**: средства с полки стоят в порядке нанесения на утро и вечер. Нажатие отмечает средство, готовое утро или вечер попадает в серию дней. Средства «2–3 раза в неделю» серию не прерывают.
   - **Расход**: по дате открытия, запасу и отметкам приложение считает, когда средство закончится. Если срок после открытия выйдет раньше, показывается он.
   - **Похожее дешевле**: тот же тип средства, общие компоненты или назначение, меньше цена за месяц. Учитываются магазины, аллергии и сочетаемость. Сильные активы и более слабый SPF вместо прежнего не предлагаются.
   - **Расходы**: кнопка «Куплено» записывает реальную цену и дату. Видны траты по месяцам и экономия на заменах.

7. **Инструменты (`app/scan.py`, `app/composition.py`, `app/weather.py`, `frontend/tools.js`)**
   - **Сканирование**: фото штрихкода или его цифры ищутся в открытой базе Open Beauty Facts. Если в Ollama есть модель, которая видит изображения (`ollama pull qwen2.5vl:3b`), приложение читает название с упаковки. Пользователь всегда подтверждает результат.
   - **Разбор состава**: объясняет список Ingredients простыми словами по словарю `data/inci.json`, отмечает аллергены, ограничения и сочетания с полкой. Незнакомые названия показываются отдельно, а не угадываются.
   - **Сравнение цен**: ориентир каталога, прошлые покупки и цены, которые пользователь увидел в магазине, плюс ссылки на поиск в Kaspi, Золотом Яблоке, Wildberries и Ozon. Автоматически магазины не читаются.
   - **Погода**: совет дня по температуре, влажности и УФ-индексу в 20 городах Казахстана (Open-Meteo, без ключа). Без интернета приложение работает без совета.
   - **Дневник кожи**: состояние, заметка и фото, сравнение двух фото, список средств, открытых за две недели до реакции. Диагнозов приложение не ставит.

8. **Память (`app/memory.py`)**
   - Аллергии, «не люблю» и «люблю» записываются в профиле или через ассистента: «У меня аллергия на ланолин». Ассистент сохраняет запись только после нажатия «Применить».
   - Аллергия исключает товары из плана, замен и аналогов, план сразу пересобирается. В каталоге указаны только ключевые компоненты, поэтому полный состав нужно проверять на упаковке.
   - Аллергии, отметки и траты не попадают на страницу, которой делятся.

9. **Минималистичный интерфейс (`DESIGN.md`)**
   - Белый фон, один шрифт и пять разделов (**Сегодня**, **План**, **Полка**, **Ассистент**, **Профиль**). Цвет есть только у полки и средств: у каждой зоны свой тон, а форма упаковки зависит от типа и объёма.
   - План показывает сумму, порядок ухода на «полке» и список покупок. На телефоне навигация внизу, вёрстка проверена на ширине `375 px`.
   - Демосценарии и техническая диагностика вынесены в отдельное окно, ссылка в профиле.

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

### 2. Optional: Live LLM Chat (Local Ollama or Cloud API)
- **Local Ollama (zero API keys)**: Install [Ollama](https://ollama.com/) and run `ollama pull qwen2.5:3b` — RoutineMatch AI automatically detects `http://127.0.0.1:11434` and uses `qwen2.5:3b` for grounded conversational chat.
- **Cloud OpenAI-compatible API** (OpenRouter, OpenAI, Gemini, Groq):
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
- Complete the 4-step wizard or open **«Режим демонстрации и диагностики»** in the profile («Демо и диагностика») for 1-click demo profiles.
- Browse the visual filterable **«Каталог»**, add items to **«Моя полка»**, set your name and cropped avatar in **«Профиль»**, and chat with the live assistant in **«ИИ-ассистент»**.

---

## Tests & AI Evaluation Benchmark

Run the automated test suite (unit & API integration tests):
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
| Profile & Avoidance Precision | 62.7% | **100.0%** | **+37.3%** |
| Goal Coverage Recall | 70.8% | **100.0%** | **+29.2%** |
| Ingredient Safety Rate (0 High Conflicts) | 85.0% | **100.0%** | **+15.0%** |
| Owned-Product Integration Rate ($0 Reuse) | 0.0% | **100.0%** | **+100.0%** |
| Budget-Shift Adaptation Rate | 100.0% | **100.0%** | +0.0% |

---

## Repository Structure

```text
routinematch-ai/
├── PLAN.md              # Architecture, MVP scope, evaluation plan & team split (written before code)
├── AGENTS.md            # Coding-agent invariants and verification workflow
├── DECISIONS.md         # Engineering decisions & agent mistakes caught and fixed
├── NEXT_STEPS.md        # Known risks, cookie session plan and feature proposals (nothing there is built yet)
├── REFLECTION.md        # Agentic development reflection (WIP for v1.0)
├── agent-logs/          # Key coding-agent session logs
├── data/
│   ├── products.json          # Curated catalog of 305 products across 9 domains & 35 categories
│   └── ingredient_rules.json  # Ingredient conflict, synergy & avoidance knowledge graph
├── app/
│   ├── config.py        # Environment-variable settings (cloud LLM + auto-detected local Ollama)
│   ├── currency.py      # Unified KZT / USD formatting & FX disclosure
│   ├── storage.py       # Workspace-isolated SQLite store (profile, identity/avatar, shelf, chat)
│   ├── models.py        # Pydantic request/response schemas
│   ├── catalog.py       # Catalog loader, brand/price/category filters & safe product recognition
│   ├── care.py          # Daily tracker, run-out forecast, cheaper analogues, spending
│   ├── scan.py          # Barcode and package photo -> product name
│   ├── composition.py   # Ingredient list explained in plain words (data/inci.json)
│   ├── weather.py       # Daily tip from Open-Meteo
│   ├── memory.py        # Allergies and tastes: ingredient matching and chat phrases
│   ├── main.py          # FastAPI REST API + static SPA hosting
│   └── ai/
│       ├── retriever.py       # Hybrid TF-IDF Semantic RAG + soft gender & structured scoring
│       ├── compatibility.py   # Ingredient conflict & synergy engine
│       ├── optimizer.py       # Exact DP MCKP budget solver & budget-diff generator
│       ├── agent.py           # 4-tool agent orchestrator (LLM tool loop + local fallback)
│       ├── catalog_answers.py # "What perfumes for winter?", "is there toothpaste?": answers from the catalog
│       ├── lexicon.py         # English and Kazakh chat requests in the words of the Russian rules
│       ├── completions.py     # Cloud model transport with Gemini fallback keys
│       ├── personal.py        # Personal chat: name, questionnaire, shelf and earlier picks
│       ├── intent.py          # Tells questions from requests; formulas for savings, cost and budget
│       └── assistant.py       # Grounded LLM chat assistant (Ollama/cloud) with apply-before-mutate
├── frontend/
│   ├── index.html, styles.css, app.js, cabinet.js, today.js, tools.js, navigation.js, settings.js  # Dependency-free responsive SPA (HTML5, CSS3, ES6)
│   ├── prefs.js                        # Theme and language, applied before the first paint
│   ├── i18n.js, i18n/en.json, kk.json  # Russian source phrases with English and Kazakh translations
│   └── images/products/                # Local product photographs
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
