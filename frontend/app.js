/* RoutineMatch AI — Russian UI, Guided 4-Step Wizard, Persistent Shelf, Single-Slot Replace & Assistant */

const WORKSPACE_STORAGE_KEY = "routinematch_workspace_id";

function getWorkspaceId() {
  let id = localStorage.getItem(WORKSPACE_STORAGE_KEY);
  if (!id) {
    id = "ws-" + Math.random().toString(36).slice(2, 10) + Date.now().toString(36).slice(-4);
    localStorage.setItem(WORKSPACE_STORAGE_KEY, id);
  }
  return id;
}

async function api(path, options = {}) {
  const headers = {
    "X-Workspace-Id": getWorkspaceId(),
    ...(options.headers || {}),
  };
  if (options.body && !(options.body instanceof FormData)) {
    headers["Content-Type"] = "application/json";
  }
  const res = await fetch(path, { ...options, headers });
  if (!res.ok) {
    let msg = `Ошибка сервера (${res.status})`;
    try {
      const err = await res.json();
      if (err.detail) msg = err.detail;
    } catch (_) {}
    throw new Error(msg);
  }
  return res.json();
}

const state = {
  metadata: null,
  catalog: [],
  currency: "KZT",
  kztRate: 500,
  fxDisclosure: "",
  llmConfigured: false,

  activeView: "routine",
  wizardOpen: false,
  wizardStep: 1,
  routineFilter: "all",
  shelfFilter: "using",

  // Persisted workspace data
  profile: null,
  routine: null,
  shelf: [],
  pinnedSlots: {},
  chat: [],
  lastFailedChatMessage: "",

  // Draft profile during wizard
  draft: null,
};

function defaultDraft() {
  return {
    domains: ["skincare", "haircare"],
    routine_complexity: "standard",
    currency: state.currency,
    skin_type: "unknown",
    skincare_goals: [],
    hair_type: "unknown",
    hair_traits: [],
    haircare_goals: [],
    body_skin_type: "unknown",
    bodycare_goals: [],
    hands_lips_goals: [],
    fragrance_families: [],
    fragrance_intensity: "unknown",
    fragrance_occasions: [],
    makeup_goals: [],
    makeup_finish: "unknown",
    makeup_coverage: "unknown",
    makeup_shade_note: "",
    avoidances: [],
    concerns_text: "",
    budget_usd: 60,
  };
}

function formatMoneyFromUsd(usd, currency = state.currency) {
  if (usd == null || Number.isNaN(Number(usd))) return currency === "KZT" ? "0 ₸" : "$0";
  if (currency === "KZT") {
    const kzt = Math.round(Number(usd) * state.kztRate);
    return `${kzt.toLocaleString("ru-RU")} ₸`;
  }
  const val = Number(usd);
  return `$${Math.abs(val - Math.round(val)) < 1e-6 ? Math.round(val) : val.toFixed(2)}`;
}

function usdToDisplayNumber(usd, currency = state.currency) {
  if (currency === "KZT") return Math.round(Number(usd) * state.kztRate);
  return Math.round(Number(usd) * 100) / 100;
}

function displayNumberToUsd(val, currency = state.currency) {
  const num = Math.max(0, Number(val) || 0);
  if (currency === "KZT") return Math.round((num / state.kztRate) * 100) / 100;
  return Math.round(num * 100) / 100;
}

function escapeHtml(str) {
  return String(str || "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function showToast(text) {
  const el = document.getElementById("global-toast");
  el.textContent = text;
  el.classList.remove("hidden");
  clearTimeout(showToast._timer);
  showToast._timer = setTimeout(() => el.classList.add("hidden"), 3200);
}

function toggleInArray(arr, value) {
  const idx = arr.indexOf(value);
  if (idx >= 0) arr.splice(idx, 1);
  else arr.push(value);
}

function slotLabel(slot) {
  return state.metadata?.slots?.[slot]?.label || slot;
}

function domainLabel(domain) {
  return state.metadata?.domain_labels?.[domain] || domain;
}

const STATUS_LABELS_RU = {
  using: "Уже есть",
  wishlist: "Хочу купить",
  finished: "Закончился",
  disliked: "Не подошёл",
};

const DEMO_PRESETS = {
  student_acne: {
    profile: {
      domains: ["skincare", "haircare"],
      routine_complexity: "standard",
      skin_type: "acne_prone",
      skincare_goals: ["acne_control", "oil_control"],
      hair_type: "straight",
      hair_traits: ["oily_scalp", "fine"],
      haircare_goals: ["dandruff_control", "scalp_health"],
      avoidances: [],
      concerns_text: "Высыпания, жирный блеск и шелушение кожи головы",
      budget_usd: 45,
    },
    shelf: [],
  },
  retinol_owner: {
    profile: {
      domains: ["skincare", "bodycare"],
      routine_complexity: "standard",
      skin_type: "dry",
      skincare_goals: ["anti_aging", "hydration", "barrier_repair"],
      body_skin_type: "dry",
      bodycare_goals: ["hydration", "odor_control"],
      avoidances: ["fragrance_sensitive"],
      concerns_text: "Сухость кожи, уже пользуюсь ретинолом",
      budget_usd: 65,
    },
    shelf: [
      { product_id: "sk-ser-03", status: "using" },
      { product_id: "sk-cln-02", status: "using" },
    ],
  },
  fragrance_makeup: {
    profile: {
      domains: ["skincare", "fragrance", "makeup"],
      routine_complexity: "minimal",
      skin_type: "combination",
      skincare_goals: ["hydration", "oil_control"],
      fragrance_families: ["woody", "fresh"],
      fragrance_intensity: "strong",
      fragrance_occasions: ["evening", "all_season"],
      makeup_goals: ["defined_eyes", "lip_color"],
      makeup_finish: "natural",
      makeup_coverage: "sheer",
      avoidances: [],
      concerns_text: "",
      budget_usd: 165,
    },
    shelf: [],
  },
};

/* ==================== INITIALIZATION ==================== */
async function init() {
  try {
    const [meta, ws] = await Promise.all([api("/api/metadata"), api("/api/workspace")]);
    state.metadata = meta;
    state.kztRate = meta.currency?.demo_kzt_per_usd || 500;
    state.fxDisclosure = meta.currency?.disclosure || "";
    applyWorkspaceState(ws);

    const cat = await api(`/api/catalog?currency=${state.currency}`);
    state.catalog = cat.products || [];

    document.getElementById("footer-fx-note").textContent = state.fxDisclosure;
    populateCategorySelects();
    bindEvents();

    if (!state.routine) {
      openWizard(1);
    } else {
      state.wizardOpen = false;
      renderAll();
    }
  } catch (err) {
    showToast(`Не удалось загрузить данные: ${err.message}`);
  }
}

function applyWorkspaceState(ws) {
  state.currency = ws.currency || "KZT";
  state.profile = ws.profile || null;
  state.routine = ws.routine || null;
  state.shelf = ws.shelf || [];
  state.pinnedSlots = ws.pinned_slots || {};
  state.chat = ws.chat || [];
  if (typeof ws.llm_configured === "boolean") {
    state.llmConfigured = ws.llm_configured;
  }
  updateCurrencyUI();
}

function updateCurrencyUI() {
  document.querySelectorAll(".currency-btn").forEach((btn) => {
    const active = btn.dataset.currency === state.currency;
    btn.classList.toggle("active", active);
    btn.setAttribute("aria-pressed", String(active));
  });
  document.querySelectorAll(".currency-unit-text").forEach((el) => {
    el.textContent = state.currency === "KZT" ? "₸" : "$";
  });
}

function switchView(viewName) {
  state.activeView = viewName;
  document.querySelectorAll(".nav-tab").forEach((btn) => {
    const active = btn.dataset.view === viewName;
    btn.classList.toggle("active", active);
    btn.setAttribute("aria-selected", String(active));
  });
  document.querySelectorAll(".view").forEach((sec) => {
    sec.classList.toggle("hidden", sec.id !== `view-${viewName}`);
    sec.classList.toggle("active", sec.id === `view-${viewName}`);
  });
  if (viewName === "chat") {
    scrollChatToBottom();
  }
}

function renderAll() {
  const usingCount = state.shelf.filter((it) => it.status === "using").length;
  const badge = document.getElementById("nav-shelf-badge");
  badge.textContent = String(usingCount);
  badge.classList.toggle("hidden", usingCount === 0);

  renderRoutineView();
  renderShelfView();
  renderChatView();
  renderProfileView();
}

/* ==================== 4-STEP WIZARD ==================== */
function openWizard(startStep = 1) {
  state.draft = state.profile
    ? { ...defaultDraft(), ...JSON.parse(JSON.stringify(state.profile)), currency: state.currency }
    : defaultDraft();
  state.wizardOpen = true;
  state.wizardStep = startStep;
  switchView("routine");
  renderAll();
}

function renderWizard() {
  const wizEl = document.getElementById("wizard-container");
  const dashEl = document.getElementById("routine-dashboard");
  wizEl.classList.toggle("hidden", !state.wizardOpen);
  dashEl.classList.toggle("hidden", state.wizardOpen || !state.routine);
  if (!state.wizardOpen || !state.draft) return;

  const step = state.wizardStep;
  const titles = {
    1: ["Какие категории вам интересны?", "Выберите только нужные направления. Парфюм и макияж не обязательны."],
    2: ["Особенности и цели", "Показаны вопросы только по выбранным категориям. Можно выбрать «Не знаю» или пропустить."],
    3: ["Что у вас уже есть?", "Добавьте имеющиеся средства — они войдут в план без повторных расходов."],
    4: ["Бюджет и сложность рутины", "Укажите комфортный бюджет и сколько шагов вы готовы делать каждый день."],
  };

  document.getElementById("wizard-step-label").textContent = `Шаг ${step} из 4`;
  document.getElementById("wizard-title").textContent = titles[step][0];
  document.getElementById("wizard-subtitle").textContent = titles[step][1];
  document.getElementById("wizard-progress-bar").style.width = `${step * 25}%`;
  document.getElementById("wizard-cancel-btn").classList.toggle("hidden", !state.routine);

  for (let i = 1; i <= 4; i++) {
    document.getElementById(`wizard-step-${i}`).classList.toggle("hidden", i !== step);
  }

  document.getElementById("wizard-back-btn").classList.toggle("hidden", step === 1);
  document.getElementById("wizard-skip-btn").classList.toggle("hidden", step !== 2 && step !== 3);
  document.getElementById("wizard-next-btn").textContent = step === 4 ? "Составить рутину" : "Далее";

  if (step === 1) renderWizardStep1();
  if (step === 2) renderWizardStep2();
  if (step === 3) renderWizardStep3();
  if (step === 4) renderWizardStep4();
}

function renderWizardStep1() {
  const grid = document.getElementById("wiz-domains-grid");
  grid.innerHTML = "";
  for (const dom of state.metadata.domains) {
    const selected = state.draft.domains.includes(dom.id);
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = `domain-card ${selected ? "selected" : ""}`;
    btn.setAttribute("aria-pressed", String(selected));
    btn.innerHTML = `<strong>${escapeHtml(dom.label)}</strong><span>${escapeHtml(dom.hint)}</span>`;
    btn.addEventListener("click", () => {
      toggleInArray(state.draft.domains, dom.id);
      if (state.draft.domains.length === 0) state.draft.domains.push(dom.id);
      renderWizardStep1();
    });
    grid.appendChild(btn);
  }
}

function buildChipSection(title, items, isSelectedFn, onToggle, accent = false) {
  const wrap = document.createElement("div");
  wrap.className = "field-block";
  const lbl = document.createElement("span");
  lbl.className = "field-label";
  lbl.textContent = title;
  const grid = document.createElement("div");
  grid.className = "chip-grid";
  for (const item of items) {
    const btn = document.createElement("button");
    btn.type = "button";
    const active = isSelectedFn(item.id);
    btn.className = `chip ${accent ? "chip-accent" : ""} ${active ? "selected" : ""}`;
    btn.setAttribute("aria-pressed", String(active));
    btn.textContent = item.label;
    btn.addEventListener("click", () => {
      onToggle(item.id);
      renderWizardStep2();
    });
    grid.appendChild(btn);
  }
  wrap.appendChild(lbl);
  wrap.appendChild(grid);
  return wrap;
}

function renderWizardStep2() {
  const m = state.metadata;
  const d = state.draft;
  const host = document.getElementById("wiz-dynamic-questions");
  host.innerHTML = "";

  if (d.domains.includes("skincare")) {
    const box = document.createElement("div");
    box.className = "subcard stack-sm";
    box.innerHTML = "<h3>Лицо</h3>";
    box.appendChild(buildChipSection("Тип кожи лица", m.skin_types, (id) => d.skin_type === id, (id) => { d.skin_type = id; }));
    box.appendChild(buildChipSection("Задачи ухода за лицом", m.skincare_goals, (id) => d.skincare_goals.includes(id), (id) => toggleInArray(d.skincare_goals, id)));
    host.appendChild(box);
  }

  if (d.domains.includes("haircare")) {
    const box = document.createElement("div");
    box.className = "subcard stack-sm";
    box.innerHTML = "<h3>Волосы и кожа головы</h3>";
    box.appendChild(buildChipSection("Текстура волос", m.hair_types, (id) => d.hair_type === id, (id) => { d.hair_type = id; }));
    box.appendChild(buildChipSection("Особенности кожи головы и волос", m.hair_traits, (id) => d.hair_traits.includes(id), (id) => toggleInArray(d.hair_traits, id)));
    box.appendChild(buildChipSection("Цели для волос", m.haircare_goals, (id) => d.haircare_goals.includes(id), (id) => toggleInArray(d.haircare_goals, id)));
    host.appendChild(box);
  }

  if (d.domains.includes("bodycare")) {
    const box = document.createElement("div");
    box.className = "subcard stack-sm";
    box.innerHTML = "<h3>Тело</h3>";
    box.appendChild(buildChipSection("Кожа тела", m.body_skin_types, (id) => d.body_skin_type === id, (id) => { d.body_skin_type = id; }));
    box.appendChild(buildChipSection("Задачи ухода за телом", m.bodycare_goals, (id) => d.bodycare_goals.includes(id), (id) => toggleInArray(d.bodycare_goals, id)));
    host.appendChild(box);
  }

  if (d.domains.includes("hands_lips")) {
    const box = document.createElement("div");
    box.className = "subcard stack-sm";
    box.innerHTML = "<h3>Руки и губы</h3>";
    box.appendChild(buildChipSection("Что подобрать", m.hands_lips_goals, (id) => d.hands_lips_goals.includes(id), (id) => toggleInArray(d.hands_lips_goals, id)));
    host.appendChild(box);
  }

  if (d.domains.includes("fragrance")) {
    const box = document.createElement("div");
    box.className = "subcard stack-sm";
    box.innerHTML = "<h3>Парфюмерия</h3>";
    box.appendChild(buildChipSection("Предпочитаемые направления аромата", m.fragrance_families, (id) => d.fragrance_families.includes(id), (id) => toggleInArray(d.fragrance_families, id)));
    box.appendChild(buildChipSection("Интенсивность", m.fragrance_intensities, (id) => d.fragrance_intensity === id, (id) => { d.fragrance_intensity = id; }));
    box.appendChild(buildChipSection("Ситуация использования", m.fragrance_occasions, (id) => d.fragrance_occasions.includes(id), (id) => toggleInArray(d.fragrance_occasions, id)));
    host.appendChild(box);
  }

  if (d.domains.includes("makeup")) {
    const box = document.createElement("div");
    box.className = "subcard stack-sm";
    box.innerHTML = "<h3>Декоративная косметика</h3>";
    box.appendChild(buildChipSection("Желаемый результат", m.makeup_goals, (id) => d.makeup_goals.includes(id), (id) => toggleInArray(d.makeup_goals, id)));
    box.appendChild(buildChipSection("Финиш", m.makeup_finishes, (id) => d.makeup_finish === id, (id) => { d.makeup_finish = id; }));
    box.appendChild(buildChipSection("Покрытие", m.makeup_coverages, (id) => d.makeup_coverage === id, (id) => { d.makeup_coverage = id; }));

    const shadeBlock = document.createElement("div");
    shadeBlock.className = "field-block";
    shadeBlock.innerHTML = `
      <label class="field-label" for="wiz-shade-input">Оттенок / подтон (если нужен тон или цвет для губ)</label>
      <input type="text" id="wiz-shade-input" value="${escapeHtml(d.makeup_shade_note || "")}" placeholder="Например: светлый нейтральный, или оставьте пустым — мы не угадываем оттенок" />
    `;
    shadeBlock.querySelector("input").addEventListener("input", (e) => {
      d.makeup_shade_note = e.target.value;
    });
    box.appendChild(shadeBlock);
    host.appendChild(box);
  }

  // Avoidances with honest scope descriptions
  const avHost = document.getElementById("wiz-avoidances-chips");
  avHost.innerHTML = "";
  const selectedScopes = [];
  for (const av of m.avoidances) {
    const active = d.avoidances.includes(av.id);
    if (active) selectedScopes.push(av.scope);
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = `chip chip-accent ${active ? "selected" : ""}`;
    btn.textContent = av.label;
    btn.title = av.scope;
    btn.addEventListener("click", () => {
      toggleInArray(d.avoidances, av.id);
      renderWizardStep2();
    });
    avHost.appendChild(btn);
  }
  const noteEl = document.getElementById("wiz-avoidance-note");
  noteEl.textContent = selectedScopes.join(" ");
  noteEl.classList.toggle("hidden", selectedScopes.length === 0);

  const concernsEl = document.getElementById("wiz-concerns");
  concernsEl.value = d.concerns_text || "";
}

function renderWizardStep3() {
  const list = document.getElementById("wiz-owned-list");
  const usingItems = state.shelf.filter((it) => it.status === "using");
  if (!usingItems.length) {
    list.innerHTML = '<p class="muted small">Пока ничего не добавлено. Можно нажать «Пропустить» и добавить средства позже на «Моей полке».</p>';
    return;
  }
  list.innerHTML = usingItems
    .map(
      (it) => `
      <div class="pick-row">
        <div class="pick-row-info">
          <strong>${escapeHtml(it.name)}</strong>
          <span>${escapeHtml(domainLabel(it.domain))} · ${escapeHtml(slotLabel(it.category))}${it.ingredients_known ? "" : " · состав не указан"}</span>
        </div>
        <button type="button" class="btn-ghost btn-sm" data-remove-wiz-shelf="${it.id}">Убрать</button>
      </div>
    `
    )
    .join("");
  list.querySelectorAll("[data-remove-wiz-shelf]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      await api(`/api/shelf/${btn.dataset.removeWizShelf}`, { method: "DELETE" });
      await reloadWorkspace();
      renderWizardStep3();
    });
  });
}

function renderWizardStep4() {
  const grid = document.getElementById("wiz-complexity-grid");
  grid.innerHTML = "";
  for (const c of state.metadata.complexities) {
    const selected = state.draft.routine_complexity === c.id;
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = `domain-card ${selected ? "selected" : ""}`;
    btn.innerHTML = `<strong>${escapeHtml(c.label)}</strong><span>${escapeHtml(c.hint)}</span>`;
    btn.addEventListener("click", () => {
      state.draft.routine_complexity = c.id;
      renderWizardStep4();
    });
    grid.appendChild(btn);
  }

  const budgetInput = document.getElementById("wiz-budget-input");
  budgetInput.step = "any";
  budgetInput.value = usdToDisplayNumber(state.draft.budget_usd, state.currency);

  const presetsUsd = [30, 50, 75, 115];
  const presetsHost = document.getElementById("wiz-budget-presets");
  presetsHost.innerHTML = "";
  for (const usd of presetsUsd) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "chip";
    btn.textContent = formatMoneyFromUsd(usd);
    btn.addEventListener("click", () => {
      state.draft.budget_usd = usd;
      budgetInput.value = usdToDisplayNumber(usd, state.currency);
    });
    presetsHost.appendChild(btn);
  }

  document.getElementById("wiz-fx-note").textContent =
    state.currency === "KZT" ? state.fxDisclosure : "Цены каталога указаны ориентировочно в USD.";
}

async function submitWizard() {
  const btn = document.getElementById("wizard-next-btn");
  btn.disabled = true;
  btn.textContent = "Подбираем набор...";
  try {
    state.draft.currency = state.currency;
    state.draft.concerns_text = document.getElementById("wiz-concerns")?.value.trim() || state.draft.concerns_text || "";
    const budgetRaw = document.getElementById("wiz-budget-input")?.value;
    if (budgetRaw !== undefined && budgetRaw !== "") {
      state.draft.budget_usd = displayNumberToUsd(budgetRaw, state.currency);
    }

    const routine = await api("/api/routine/generate", {
      method: "POST",
      body: JSON.stringify(state.draft),
    });
    state.routine = routine;
    state.profile = { ...state.draft };
    state.wizardOpen = false;
    await reloadWorkspace();
    showToast("Персональная рутина готова и сохранена");
  } catch (err) {
    showToast(err.message);
  } finally {
    btn.disabled = false;
    btn.textContent = "Составить рутину";
  }
}

/* ==================== ROUTINE VIEW ==================== */
function renderRoutineView() {
  renderWizard();
  if (state.wizardOpen || !state.routine) return;

  const r = state.routine;

  // Incomplete routine banner
  const incAlert = document.getElementById("incomplete-alert");
  if (!r.is_complete_routine) {
    incAlert.classList.remove("hidden");
    document.getElementById("incomplete-missing-text").textContent =
      `В текущий набор не вошли базовые категории: ${(r.missing_slot_labels || []).join(", ")}.`;
    document.getElementById("incomplete-solutions-list").innerHTML = (r.budget_solutions || [])
      .map((s) => `<li>${escapeHtml(s)}</li>`)
      .join("");
  } else {
    incAlert.classList.add("hidden");
  }

  // Unresolved owned items notice
  const unresAlert = document.getElementById("unresolved-owned-alert");
  if (r.unresolved_owned && r.unresolved_owned.length) {
    unresAlert.classList.remove("hidden");
    document.getElementById("unresolved-owned-list").innerHTML = r.unresolved_owned
      .map((m) => `<li>${escapeHtml(m)}</li>`)
      .join("");
  } else {
    unresAlert.classList.add("hidden");
  }

  // Top 3 questions summary
  document.getElementById("routine-summary-text").textContent = r.summary;
  const buyCount = r.steps.filter((s) => s.status === "recommended").length;
  const ownedCount = r.steps.filter((s) => s.status === "owned").length;

  document.getElementById("sum-buy-cost").textContent = formatMoneyFromUsd(r.total_new_spend_usd);
  document.getElementById("sum-buy-sub").textContent =
    buyCount === 0 ? "докупать ничего не нужно" : `${buyCount} поз. · разовая покупка`;

  document.getElementById("sum-owned-count").textContent = `${ownedCount} поз.`;
  document.getElementById("sum-owned-sub").textContent =
    ownedCount > 0 ? `экономия ~${formatMoneyFromUsd(r.owned_savings_usd)}` : "можно добавить на «Моей полке»";

  document.getElementById("sum-budget-cap").textContent = formatMoneyFromUsd(r.budget_usd);
  document.getElementById("sum-monthly-sub").textContent = `~${formatMoneyFromUsd(r.estimated_monthly_cost_usd)} / мес (прибл.)`;

  // Budget rebalance input
  const rebInput = document.getElementById("live-budget-input");
  rebInput.step = "any";
  rebInput.value = usdToDisplayNumber(r.budget_usd, state.currency);
  document.getElementById("fx-disclosure-inline").textContent =
    state.currency === "KZT" ? "ориентировочный демо-курс: 1 USD ≈ 500 ₸" : "ориентир каталога в USD";

  // Budget diff
  const diffBox = document.getElementById("budget-diff-box");
  const realDiffs = (r.budget_diff || []).filter((d) => d.action !== "kept");
  if (realDiffs.length > 0) {
    diffBox.classList.remove("hidden");
    document.getElementById("budget-diff-list").innerHTML = realDiffs
      .map((d) => {
        const title =
          d.action === "removed"
            ? `${d.slot_label}: убрано ${d.previous_product}`
            : d.action === "added"
            ? `${d.slot_label}: добавлено ${d.new_product}`
            : `${d.slot_label}: ${d.previous_product} → ${d.new_product}`;
        return `
          <div class="diff-row">
            <div>
              <strong>${escapeHtml(title)}</strong>
              <div class="muted small">${escapeHtml(d.reason)}</div>
            </div>
            <span style="white-space:nowrap;font-weight:600;">${escapeHtml(d.display_delta || "")}</span>
          </div>
        `;
      })
      .join("");
  } else {
    diffBox.classList.add("hidden");
  }

  // Daily Sequence Schedule
  const schedHost = document.getElementById("schedule-sections");
  const blocks = [
    ["Утро", r.schedule?.am],
    ["Вечер", r.schedule?.pm],
    ["Волосы и кожа головы", r.schedule?.haircare],
    ["Тело, руки и губы", r.schedule?.body_hands],
    ["По желанию (аромат и макияж)", r.schedule?.optional_extras],
  ].filter(([, items]) => items && items.length > 0);

  schedHost.innerHTML = blocks
    .map(
      ([heading, items]) => `
      <div class="schedule-block">
        <h4>${escapeHtml(heading)}</h4>
        <ol class="schedule-ol">
          ${items
            .map(
              (it) => `
              <li>
                <strong>${escapeHtml(it.product_name)}</strong>
                ${it.status === "owned" ? '<span class="status-badge badge-owned">Уже есть</span>' : ""}
                <span class="schedule-meta">${escapeHtml(it.slot_label)} · ${escapeHtml(it.usage_note)}</span>
              </li>
            `
            )
            .join("")}
        </ol>
      </div>
    `
    )
    .join("");

  // Routine Cards
  const grid = document.getElementById("routine-cards-grid");
  const filteredSteps = r.steps.filter((s) =>
    state.routineFilter === "all" ? true : s.status === state.routineFilter
  );

  if (!filteredSteps.length) {
    grid.innerHTML = '<p class="muted">В выбранном фильтре средств нет.</p>';
  } else {
    grid.innerHTML = filteredSteps
      .map((s) => {
        const isOwned = s.status === "owned";
        const statusBadge = isOwned
          ? '<span class="status-badge badge-owned">Уже есть</span>'
          : '<span class="status-badge badge-buy">Нужно купить</span>';
        const pinBadge = s.is_pinned ? ' <span class="status-badge badge-pinned">Закреплено</span>' : "";
        const priceHtml = isOwned
          ? `<span class="price-strong">${formatMoneyFromUsd(0)}</span><span class="muted small">уже на полке</span>`
          : `<span class="price-strong">${formatMoneyFromUsd(s.effective_cost_usd)}</span><span class="muted small">${escapeHtml(s.price_source || "")}</span>`;

        const reasons = (s.match_reasons && s.match_reasons.length ? s.match_reasons : [s.rationale]).slice(0, 3);
        const limitationsHtml = (s.data_limitations || [])
          .map((lim) => `<div class="limitation-note">${escapeHtml(lim)}</div>`)
          .join("");

        return `
          <article class="product-card ${isOwned ? "owned-card" : ""}">
            <div class="product-card-top">
              <span class="category-tag">${escapeHtml(s.domain_label || domainLabel(s.domain))} · ${escapeHtml(s.slot_label)}</span>
              <div>${statusBadge}${pinBadge}</div>
            </div>

            <div class="product-name">${escapeHtml(s.name)}</div>

            <div class="product-price-line">${priceHtml}</div>

            <div class="muted small">Когда использовать: ${escapeHtml(s.usage_time)}</div>

            <ul class="reason-list">
              ${reasons.map((rs) => `<li>${escapeHtml(rs)}</li>`).join("")}
            </ul>

            ${limitationsHtml}

            <div class="product-details-drawer hidden" id="details-${escapeHtml(s.slot)}-${escapeHtml(s.product_id)}">
              <div><strong>Бренд:</strong> ${escapeHtml(s.brand)}</div>
              ${s.size_ml ? `<div><strong>Объём:</strong> ${s.size_ml} мл · ориентировочно на ~${s.estimated_days_supply} дн.</div>` : ""}
              <div><strong>Ключевые компоненты:</strong> ${
                s.ingredients_known
                  ? escapeHtml((s.key_ingredients || []).join(", ") || "не указаны")
                  : "состав не указан (проверка совместимости не выполнялась)"
              }</div>
              ${s.description ? `<div>${escapeHtml(s.description)}</div>` : ""}
            </div>

            <div class="card-actions">
              <button type="button" class="btn-secondary btn-sm" data-action="replace" data-slot="${escapeHtml(s.slot)}" data-pid="${escapeHtml(s.product_id)}">Заменить</button>
              ${
                !isOwned
                  ? `<button type="button" class="btn-secondary btn-sm" data-action="mark-owned" data-pid="${escapeHtml(s.product_id)}">Купил / Уже есть</button>`
                  : ""
              }
              ${
                !isOwned
                  ? `<button type="button" class="btn-ghost btn-sm" data-action="pin" data-slot="${escapeHtml(s.slot)}" data-pid="${escapeHtml(s.product_id)}" data-pinned="${s.is_pinned ? "1" : "0"}">${s.is_pinned ? "Открепить" : "Закрепить"}</button>`
                  : ""
              }
              <button type="button" class="btn-ghost btn-sm" data-action="dislike" data-slot="${escapeHtml(s.slot)}" data-pid="${escapeHtml(s.product_id)}" data-name="${escapeHtml(s.name)}">Не подошло</button>
              <button type="button" class="btn-ghost btn-sm" data-action="details" data-target="details-${escapeHtml(s.slot)}-${escapeHtml(s.product_id)}">Подробнее</button>
            </div>
          </article>
        `;
      })
      .join("");

    grid.querySelectorAll("[data-action]").forEach((btn) => {
      btn.addEventListener("click", () => handleCardAction(btn));
    });
  }

  // Compatibility & Notices
  const compatCard = document.getElementById("compatibility-card");
  const compatContent = document.getElementById("compatibility-content");
  const itemsHtml = [];

  for (const c of r.conflicts || []) {
    itemsHtml.push(`
      <div class="alert ${c.severity === "high" ? "alert-danger" : "alert-warning"}">
        <div class="alert-title">${escapeHtml(c.title)}</div>
        <div>${escapeHtml(c.explanation)}</div>
        ${c.resolution ? `<div class="small"><strong>Что сделать:</strong> ${escapeHtml(c.resolution)}</div>` : ""}
      </div>
    `);
  }
  for (const w of r.warnings || []) {
    itemsHtml.push(`<div class="alert alert-warning">${escapeHtml(w)}</div>`);
  }
  for (const syn of r.synergies || []) {
    itemsHtml.push(`
      <div class="alert alert-success">
        <div class="alert-title">${escapeHtml(syn.title)}</div>
        <div>${escapeHtml(syn.explanation)}</div>
      </div>
    `);
  }

  if (itemsHtml.length) {
    compatCard.classList.remove("hidden");
    compatContent.innerHTML = itemsHtml.join("");
  } else {
    compatCard.classList.add("hidden");
  }
}

async function handleCardAction(btn) {
  const action = btn.dataset.action;
  if (action === "details") {
    const drawer = document.getElementById(btn.dataset.target);
    if (drawer) {
      const hidden = drawer.classList.toggle("hidden");
      btn.textContent = hidden ? "Подробнее" : "Скрыть";
    }
    return;
  }

  if (action === "replace") {
    await openReplaceModal(btn.dataset.slot, btn.dataset.pid);
    return;
  }

  if (action === "mark-owned") {
    try {
      await api("/api/shelf", {
        method: "POST",
        body: JSON.stringify({ product_id: btn.dataset.pid, status: "using", in_active_routine: true }),
      });
      await reloadWorkspace();
      showToast("Перенесено на «Мою полку» и исключено из новых расходов");
    } catch (err) {
      showToast(err.message);
    }
    return;
  }

  if (action === "pin") {
    const currentlyPinned = btn.dataset.pinned === "1";
    try {
      await api("/api/routine/pin", {
        method: "POST",
        body: JSON.stringify({
          slot: btn.dataset.slot,
          product_id: btn.dataset.pid,
          pinned: !currentlyPinned,
        }),
      });
      await reloadWorkspace();
      showToast(currentlyPinned ? "Средство откреплено" : "Средство закреплено — сохранится при перерасчёте бюджета");
    } catch (err) {
      showToast(err.message);
    }
    return;
  }

  if (action === "dislike") {
    try {
      await api("/api/shelf", {
        method: "POST",
        body: JSON.stringify({
          product_id: btn.dataset.pid.startsWith("sh-") || btn.dataset.pid.startsWith("owned-") ? null : btn.dataset.pid,
          name: btn.dataset.name,
          category: btn.dataset.slot,
          status: "disliked",
          in_active_routine: false,
        }),
      });
      // Re-run routine excluding disliked item
      if (state.profile) {
        await api("/api/routine/generate", {
          method: "POST",
          body: JSON.stringify({ ...state.profile, currency: state.currency }),
        });
      }
      await reloadWorkspace();
      showToast("Отмечено как «Не подошло» и заменено в рутине");
    } catch (err) {
      showToast(err.message);
    }
  }
}

/* ==================== SINGLE-SLOT REPLACE MODAL ==================== */
async function openReplaceModal(slot, currentPid) {
  const modal = document.getElementById("replace-modal");
  document.getElementById("replace-modal-title").textContent = `Заменить: ${slotLabel(slot)}`;
  const list = document.getElementById("replace-alternatives-list");
  list.innerHTML = '<p class="muted">Подбираем альтернативы...</p>';
  openModal("replace-modal");

  try {
    const data = await api(
      `/api/routine/alternatives?slot=${encodeURIComponent(slot)}&current_product_id=${encodeURIComponent(currentPid || "")}`
    );
    const alts = data.alternatives || [];
    if (!alts.length) {
      list.innerHTML = '<p class="muted">Подходящих альтернатив в каталоге с текущими фильтрами не найдено.</p>';
      return;
    }
    list.innerHTML = alts
      .map(
        (a) => `
        <div class="alt-card">
          <div class="stack-xs">
            <strong>${escapeHtml(a.name)}</strong>
            <div class="muted small">${escapeHtml(a.display_price)} (${escapeHtml(a.display_delta)}) · ${escapeHtml(a.usage_time)}</div>
            <div class="small">${(a.differences || []).map(escapeHtml).join(" · ")}</div>
            ${a.match_reasons?.length ? `<div class="muted small">${a.match_reasons.map(escapeHtml).join(". ")}</div>` : ""}
            ${a.data_limitations?.length ? `<div class="limitation-note">${escapeHtml(a.data_limitations[0])}</div>` : ""}
          </div>
          <button type="button" class="btn-primary btn-sm" data-choose-alt="${escapeHtml(a.product_id)}">Выбрать</button>
        </div>
      `
      )
      .join("");

    list.querySelectorAll("[data-choose-alt]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        btn.disabled = true;
        try {
          await api("/api/routine/replace-step", {
            method: "POST",
            body: JSON.stringify({
              slot,
              new_product_id: btn.dataset.chooseAlt,
              pin_after_replace: true,
            }),
          });
          closeModal("replace-modal");
          await reloadWorkspace();
          showToast("Шаг заменён и закреплён — остальная рутина сохранена");
        } catch (err) {
          showToast(err.message);
        }
      });
    });
  } catch (err) {
    list.innerHTML = `<div class="alert alert-danger">${escapeHtml(err.message)}</div>`;
  }
}

/* ==================== SHELF VIEW ==================== */
function computePaoText(item) {
  if (!item.opened_date) return "";
  if (item.pao_months) {
    const dt = new Date(item.opened_date + "T00:00:00");
    if (!Number.isNaN(dt.getTime())) {
      dt.setMonth(dt.getMonth() + Number(item.pao_months));
      const until = dt.toISOString().slice(0, 10);
      return `Открыто: ${item.opened_date} · PAO ${item.pao_months} мес. (до ${until})`;
    }
  }
  return `Открыто: ${item.opened_date}`;
}

function renderShelfView() {
  const host = document.getElementById("shelf-items-list");
  const filtered = state.shelf.filter((it) =>
    state.shelfFilter === "all" ? true : it.status === state.shelfFilter
  );

  if (!filtered.length) {
    host.innerHTML = `
      <div class="subcard">
        <p class="muted">В разделе «${escapeHtml(
          state.shelfFilter === "all" ? "Вся история" : STATUS_LABELS_RU[state.shelfFilter]
        )}» пока пусто. Нажмите «+ Добавить средство», чтобы внести свою косметику или список покупок.</p>
      </div>
    `;
    return;
  }

  host.innerHTML = filtered
    .map((it) => {
      const paoStr = computePaoText(it);
      const supplyStr =
        !paoStr && it.estimated_days_supply
          ? `Ориентировочный расход: ~${it.estimated_days_supply} дн. (приблизительно)`
          : "";
      const badgeClass =
        it.status === "using"
          ? "badge-owned"
          : it.status === "disliked"
          ? "badge-danger"
          : it.status === "finished"
          ? "badge-warn"
          : "badge-buy";

      return `
        <div class="shelf-card">
          <div class="shelf-card-head">
            <div>
              <strong>${escapeHtml(it.name)}</strong>
              <div class="muted small">${escapeHtml(domainLabel(it.domain))} · ${escapeHtml(slotLabel(it.category))}${
        it.brand ? ` · ${escapeHtml(it.brand)}` : ""
      }</div>
            </div>
            <div>
              <span class="status-badge ${badgeClass}">${escapeHtml(STATUS_LABELS_RU[it.status] || it.status)}</span>
              ${
                it.status === "using" && !it.in_active_routine
                  ? ' <span class="status-badge badge-buy">Вне активной рутины</span>'
                  : ""
              }
            </div>
          </div>

          <div class="shelf-meta-row">
            ${it.price_usd != null ? `<span>Ориентир цены: ${formatMoneyFromUsd(it.price_usd)}</span>` : ""}
            ${paoStr ? `<span>${escapeHtml(paoStr)}</span>` : ""}
            ${supplyStr ? `<span>${escapeHtml(supplyStr)}</span>` : ""}
          </div>

          ${
            !it.ingredients_known
              ? '<div class="limitation-note">Состав не указан — проверка совместимости активов для этого средства не выполнялась.</div>'
              : ""
          }
          ${it.notes ? `<p class="small">Заметка: ${escapeHtml(it.notes)}</p>` : ""}

          <div class="card-actions">
            ${
              it.status !== "using"
                ? `<button type="button" class="btn-secondary btn-sm" data-shelf-status="using" data-id="${it.id}">Использую</button>`
                : `<button type="button" class="btn-secondary btn-sm" data-shelf-toggle-active="${it.in_active_routine ? "0" : "1"}" data-id="${it.id}">${
                    it.in_active_routine ? "Убрать из активной рутины" : "Вернуть в рутину"
                  }</button>`
            }
            ${
              it.status !== "finished"
                ? `<button type="button" class="btn-ghost btn-sm" data-shelf-status="finished" data-id="${it.id}">Закончился</button>`
                : ""
            }
            ${
              it.status !== "disliked"
                ? `<button type="button" class="btn-ghost btn-sm" data-shelf-status="disliked" data-id="${it.id}">Не подошёл</button>`
                : ""
            }
            <button type="button" class="btn-ghost btn-sm" data-shelf-edit="${it.id}">Изменить</button>
            <button type="button" class="btn-ghost btn-sm danger-text" data-shelf-delete="${it.id}">Удалить</button>
          </div>
        </div>
      `;
    })
    .join("");

  host.querySelectorAll("[data-shelf-status]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const status = btn.dataset.shelfStatus;
      await api(`/api/shelf/${btn.dataset.id}`, {
        method: "PATCH",
        body: JSON.stringify({ status, in_active_routine: status === "using" }),
      });
      await reloadWorkspace();
      showToast(`Статус обновлён: ${STATUS_LABELS_RU[status]}`);
    });
  });

  host.querySelectorAll("[data-shelf-toggle-active]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const active = btn.dataset.shelfToggleActive === "1";
      await api(`/api/shelf/${btn.dataset.id}`, {
        method: "PATCH",
        body: JSON.stringify({ in_active_routine: active }),
      });
      await reloadWorkspace();
      showToast(active ? "Средство снова учитывается в рутине" : "Убрано из активной рутины (история сохранена)");
    });
  });

  host.querySelectorAll("[data-shelf-edit]").forEach((btn) => {
    btn.addEventListener("click", () => openEditShelfModal(btn.dataset.shelfEdit));
  });

  host.querySelectorAll("[data-shelf-delete]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      await api(`/api/shelf/${btn.dataset.shelfDelete}`, { method: "DELETE" });
      await reloadWorkspace();
      showToast("Средство удалено с полки");
    });
  });
}

/* ==================== SMART ADD-TO-SHELF MODAL ==================== */
function openAddProductModal() {
  document.getElementById("add-search-input").value = "";
  document.getElementById("add-resolution-box").classList.add("hidden");
  document.getElementById("add-resolution-box").innerHTML = "";
  document.getElementById("add-manual-form").classList.add("hidden");
  renderAddCatalogList();
  openModal("add-product-modal");
  document.getElementById("add-search-input").focus();
}

function renderAddCatalogList() {
  const q = (document.getElementById("add-search-input").value || "").trim().toLowerCase();
  const dom = document.getElementById("add-catalog-domain-filter").value || "";
  const list = document.getElementById("add-catalog-list");

  const filtered = state.catalog
    .filter((p) => {
      if (dom && p.domain !== dom) return false;
      if (q) {
        const hay = `${p.brand} ${p.name} ${p.domain_label} ${p.category_label}`.toLowerCase();
        return hay.includes(q);
      }
      return true;
    })
    .slice(0, 25);

  if (!filtered.length) {
    list.innerHTML = '<p class="muted small">В каталоге ничего не найдено — нажмите «Найти» выше, чтобы добавить средство вручную с выбором категории.</p>';
    return;
  }

  list.innerHTML = filtered
    .map(
      (p) => `
      <div class="pick-row">
        <div class="pick-row-info">
          <strong>${escapeHtml(p.name)}</strong>
          <span>${escapeHtml(p.domain_label)} · ${escapeHtml(p.category_label)} · ${formatMoneyFromUsd(p.price_usd)}</span>
        </div>
        <button type="button" class="btn-secondary btn-sm" data-quick-add="${escapeHtml(p.id)}">Добавить</button>
      </div>
    `
    )
    .join("");

  list.querySelectorAll("[data-quick-add]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      await addCatalogProductToShelf(btn.dataset.quickAdd);
    });
  });
}

async function addCatalogProductToShelf(productId, status = "using") {
  try {
    await api("/api/shelf", {
      method: "POST",
      body: JSON.stringify({ product_id: productId, status, in_active_routine: status === "using" }),
    });
    closeModal("add-product-modal");
    await reloadWorkspace();
    if (state.wizardOpen && state.wizardStep === 3) renderWizardStep3();
    showToast("Средство добавлено на «Мою полку»");
  } catch (err) {
    showToast(err.message);
  }
}

async function checkTypedProduct() {
  const q = document.getElementById("add-search-input").value.trim();
  if (!q) return;

  const box = document.getElementById("add-resolution-box");
  const manualForm = document.getElementById("add-manual-form");
  box.classList.remove("hidden");
  box.innerHTML = '<p class="muted small">Проверяем совпадения в каталоге...</p>';
  manualForm.classList.add("hidden");

  try {
    const res = await api(`/api/owned/resolve?currency=${state.currency}`, {
      method: "POST",
      body: JSON.stringify({ custom_name: q }),
    });

    if (res.status === "exact_match" && res.matched_product) {
      const m = res.matched_product;
      box.innerHTML = `
        <div class="alert alert-success">
          <div class="alert-title">${escapeHtml(res.message)}</div>
          <div style="margin-top:8px;display:flex;gap:8px;flex-wrap:wrap;">
            <button type="button" class="btn-primary btn-sm" id="res-confirm-exact">Добавить на полку</button>
            <button type="button" class="btn-secondary btn-sm" id="res-open-manual">Это другое средство — добавить вручную</button>
          </div>
        </div>
      `;
      document.getElementById("res-confirm-exact").addEventListener("click", () => addCatalogProductToShelf(m.product_id));
      document.getElementById("res-open-manual").addEventListener("click", () => showManualForm(q, res.suggested_category));
      return;
    }

    if (res.status === "ambiguous" && res.candidates?.length) {
      box.innerHTML = `
        <div class="alert alert-warning">
          <div class="alert-title">${escapeHtml(res.message)}</div>
        </div>
        <div class="stack-xs">
          ${res.candidates
            .map(
              (c) => `
              <div class="pick-row">
                <div class="pick-row-info">
                  <strong>${escapeHtml(c.name)}</strong>
                  <span>${escapeHtml(c.domain_label)} · ${escapeHtml(c.category_label)} · ${escapeHtml(c.display_price)}</span>
                </div>
                <button type="button" class="btn-primary btn-sm" data-pick-cand="${escapeHtml(c.product_id)}">Это оно</button>
              </div>
            `
            )
            .join("")}
        </div>
        <button type="button" class="btn-secondary btn-sm" id="res-ambig-manual">Ни один не подходит — добавить вручную</button>
      `;
      box.querySelectorAll("[data-pick-cand]").forEach((btn) => {
        btn.addEventListener("click", () => addCatalogProductToShelf(btn.dataset.pickCand));
      });
      document.getElementById("res-ambig-manual").addEventListener("click", () => showManualForm(q, res.suggested_category));
      return;
    }

    // needs_confirmation: unknown product -> NEVER auto-added, require manual category confirmation
    box.innerHTML = `<div class="alert alert-warning">${escapeHtml(res.message)}</div>`;
    showManualForm(q, res.suggested_category);
  } catch (err) {
    box.innerHTML = `<div class="alert alert-danger">${escapeHtml(err.message)}</div>`;
  }
}

function showManualForm(name, suggestedCategory) {
  const form = document.getElementById("add-manual-form");
  form.classList.remove("hidden");
  document.getElementById("manual-name-input").value = name;
  const sel = document.getElementById("manual-category-select");
  sel.value = suggestedCategory && state.metadata.slots[suggestedCategory] ? suggestedCategory : "";
  document.getElementById("manual-opened-input").value = "";
  document.getElementById("manual-pao-input").value = "";
  document.getElementById("manual-notes-input").value = "";
}

async function saveManualShelfItem() {
  const name = document.getElementById("manual-name-input").value.trim();
  const category = document.getElementById("manual-category-select").value;
  if (!name) {
    showToast("Введите название средства");
    return;
  }
  if (!category) {
    showToast("Выберите категорию вручную перед сохранением");
    return;
  }
  const status = document.getElementById("manual-status-select").value;
  const openedDate = document.getElementById("manual-opened-input").value || null;
  const paoRaw = document.getElementById("manual-pao-input").value;
  const notes = document.getElementById("manual-notes-input").value.trim();

  try {
    await api("/api/shelf", {
      method: "POST",
      body: JSON.stringify({
        name,
        category,
        status,
        in_active_routine: status === "using",
        opened_date: openedDate,
        pao_months: paoRaw ? Number(paoRaw) : null,
        notes,
        ingredients_known: false,
      }),
    });
    closeModal("add-product-modal");
    await reloadWorkspace();
    if (state.wizardOpen && state.wizardStep === 3) renderWizardStep3();
    showToast("Средство добавлено вручную (состав не указан)");
  } catch (err) {
    showToast(err.message);
  }
}

function openEditShelfModal(itemId) {
  const it = state.shelf.find((x) => x.id === itemId);
  if (!it) return;
  document.getElementById("edit-shelf-id").value = it.id;
  document.getElementById("edit-shelf-name").value = it.name;
  document.getElementById("edit-shelf-category").value = it.category;
  document.getElementById("edit-shelf-status").value = it.status;
  document.getElementById("edit-shelf-active").checked = Boolean(it.in_active_routine);
  document.getElementById("edit-shelf-opened").value = it.opened_date || "";
  document.getElementById("edit-shelf-pao").value = it.pao_months || "";
  document.getElementById("edit-shelf-notes").value = it.notes || "";
  openModal("edit-shelf-modal");
}

/* ==================== CHAT VIEW ==================== */
function renderChatView() {
  const banner = document.getElementById("chat-status-banner");
  banner.textContent = state.llmConfigured
    ? "Внешняя ИИ-модель подключена · рекомендации привязаны к каталогу и вашей полке."
    : "Внешняя ИИ-модель не подключена — работает локальный помощник по каталогу (без генеративного ИИ). Изменения применяются только после подтверждения.";

  const box = document.getElementById("chat-messages");
  if (!state.chat.length) {
    box.innerHTML = `
      <div class="chat-bubble assistant">
        <span class="chat-source-tag">${state.llmConfigured ? "Ассистент" : "Локальный помощник по каталогу"}</span>
        Спросите о текущей рутине или попросите что-то изменить: например, снизить бюджет, убрать лишние шаги, заменить аромат на менее интенсивный или отметить средство как уже купленное.
      </div>
    `;
    return;
  }

  box.innerHTML = state.chat
    .map((m) => {
      if (m.role === "user") {
        return `<div class="chat-bubble user"><div class="chat-msg-text">${escapeHtml(m.content)}</div></div>`;
      }
      const sourceLabel =
        m.ai_source === "llm"
          ? "ИИ-ассистент"
          : m.ai_source === "llm_unavailable"
          ? "Внешняя модель недоступна · локальный расчёт"
          : "Локальный помощник по каталогу";

      let proposalHtml = "";
      if (m.proposal) {
        const p = m.proposal;
        const pStatus = m.proposal_status || "pending";
        const actionsList = (p.actions || [])
          .map((a) => {
            const headline = a.old_product_name && a.product_name
              ? `${a.old_product_name} → ${a.product_name}`
              : a.product_name || a.old_product_name || "";
            const showReason = a.reason && a.reason !== headline;
            return `
              <div class="proposal-action-item">
                <strong>${escapeHtml(headline || a.reason)}</strong>
                ${a.display_delta ? `<span class="muted"> (${escapeHtml(a.display_delta)})</span>` : ""}
                ${showReason && headline ? `<div class="muted small">${escapeHtml(a.reason)}</div>` : ""}
              </div>
            `;
          })
          .join("");

        const controls =
          pStatus === "pending"
            ? `
              <div class="proposal-btns">
                <button type="button" class="btn-primary btn-sm" data-apply-proposal="${m.id}" data-decision="apply">Применить</button>
                <button type="button" class="btn-secondary btn-sm" data-apply-proposal="${m.id}" data-decision="reject">Отклонить</button>
              </div>
            `
            : `<div class="small" style="margin-top:6px;font-weight:600;color:${
                pStatus === "applied" ? "var(--success-ink)" : "var(--ink-muted)"
              };">${pStatus === "applied" ? "Изменения применены" : "Предложение отклонено"}</div>`;

        proposalHtml = `
          <div class="proposal-card">
            <strong>${escapeHtml(p.title)}</strong>
            <div class="small">${escapeHtml(p.summary)}</div>
            ${actionsList}
            ${controls}
          </div>
        `;
      }

      return `
        <div class="chat-bubble assistant">
          <span class="chat-source-tag">${escapeHtml(sourceLabel)}</span>
          <div class="chat-msg-text">${escapeHtml(m.content)}</div>
          ${proposalHtml}
        </div>
      `;
    })
    .join("");

  box.querySelectorAll("[data-apply-proposal]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      btn.disabled = true;
      try {
        const res = await api("/api/chat/apply", {
          method: "POST",
          body: JSON.stringify({
            message_id: btn.dataset.applyProposal,
            decision: btn.dataset.decision,
          }),
        });
        applyWorkspaceState(res.workspace);
        renderAll();
        showToast(btn.dataset.decision === "apply" ? "Изменения применены к рутине" : "Предложение отклонено");
      } catch (err) {
        showToast(err.message);
      }
    });
  });

  scrollChatToBottom();
}

function scrollChatToBottom() {
  const box = document.getElementById("chat-messages");
  if (box) box.scrollTop = box.scrollHeight;
}

async function sendChatMessage(text) {
  const trimmed = text.trim();
  if (!trimmed) return;

  const sendBtn = document.getElementById("chat-send-btn");
  const errBar = document.getElementById("chat-error-bar");
  errBar.classList.add("hidden");
  sendBtn.disabled = true;
  state.lastFailedChatMessage = "";

  try {
    const res = await api("/api/chat", {
      method: "POST",
      body: JSON.stringify({ message: trimmed }),
    });
    state.llmConfigured = Boolean(res.llm_configured);
    state.chat.push(res.user_message, res.assistant_message);
    document.getElementById("chat-input").value = "";
    renderChatView();
  } catch (err) {
    state.lastFailedChatMessage = trimmed;
    document.getElementById("chat-error-text").textContent = `Не удалось отправить сообщение: ${err.message}. Диалог сохранён.`;
    errBar.classList.remove("hidden");
  } finally {
    sendBtn.disabled = false;
  }
}

/* ==================== PROFILE VIEW ==================== */
function renderProfileView() {
  const host = document.getElementById("profile-summary-body");
  if (!state.profile) {
    host.innerHTML = '<p class="muted">Анкета ещё не заполнена. Нажмите «Редактировать анкету», чтобы начать.</p>';
    return;
  }
  const p = state.profile;
  const compLabel = state.metadata.complexities.find((c) => c.id === p.routine_complexity)?.label || p.routine_complexity;
  const domLabels = (p.domains || []).map(domainLabel).join(", ");
  const avLabels = (p.avoidances || [])
    .map((id) => state.metadata.avoidances.find((a) => a.id === id)?.label || id)
    .join(", ");

  host.innerHTML = `
    <div class="profile-kv-grid">
      <div class="subcard">
        <div class="field-label">Выбранные категории</div>
        <strong>${escapeHtml(domLabels || "—")}</strong>
      </div>
      <div class="subcard">
        <div class="field-label">Сложность рутины</div>
        <strong>${escapeHtml(compLabel)}</strong>
      </div>
      <div class="subcard">
        <div class="field-label">Бюджет и валюта</div>
        <strong>${formatMoneyFromUsd(p.budget_usd)} (${escapeHtml(state.currency)})</strong>
      </div>
      <div class="subcard">
        <div class="field-label">Фильтры ограничений</div>
        <strong>${escapeHtml(avLabels || "Не заданы")}</strong>
      </div>
    </div>
    ${p.concerns_text ? `<div class="subcard"><div class="field-label">Комментарий</div><p>${escapeHtml(p.concerns_text)}</p></div>` : ""}
  `;
}

/* ==================== DEMO & DIAGNOSTICS MODAL ==================== */
function openDemoModal() {
  const diagInfo = document.getElementById("diag-engine-info");
  const traceHost = document.getElementById("diag-trace-list");

  if (state.routine) {
    diagInfo.textContent = `Режим последнего подбора: ${state.routine.ai_mode_used} · модель: ${state.routine.model_used} · валюта: ${state.currency}`;
    const trace = state.routine.tool_trace || [];
    traceHost.innerHTML = trace.length
      ? trace
          .map(
            (t) => `
            <div class="trace-item">
              <strong>#${t.step} ${escapeHtml(t.tool_name)}</strong> (${t.duration_ms.toFixed(1)} ms)<br/>
              ${escapeHtml(t.summary)}
            </div>
          `
          )
          .join("")
      : '<p class="muted small">Трассировка отсутствует.</p>';
  } else {
    diagInfo.textContent = "Рутина ещё не строилась.";
    traceHost.innerHTML = "";
  }
  openModal("demo-modal");
}

async function applyDemoPreset(key) {
  const preset = DEMO_PRESETS[key];
  if (!preset) return;
  try {
    await api("/api/workspace/reset", { method: "POST" });
    await api("/api/workspace/currency", {
      method: "PUT",
      body: JSON.stringify({ currency: state.currency }),
    });
    for (const sh of preset.shelf) {
      await api("/api/shelf", { method: "POST", body: JSON.stringify(sh) });
    }
    await api("/api/routine/generate", {
      method: "POST",
      body: JSON.stringify({ ...defaultDraft(), ...preset.profile, currency: state.currency }),
    });
    closeModal("demo-modal");
    state.wizardOpen = false;
    await reloadWorkspace();
    switchView("routine");
    showToast("Демо-сценарий загружен");
  } catch (err) {
    showToast(err.message);
  }
}

/* ==================== MODALS & HELPERS ==================== */
function openModal(id) {
  document.getElementById(id).classList.remove("hidden");
}

function closeModal(id) {
  document.getElementById(id).classList.add("hidden");
}

function populateCategorySelects() {
  const slotEntries = Object.entries(state.metadata.slots).sort((a, b) => a[1].order - b[1].order);
  const optionsHtml =
    '<option value="">— Выберите категорию —</option>' +
    slotEntries
      .map(([k, meta]) => `<option value="${k}">${escapeHtml(domainLabel(meta.domain))} · ${escapeHtml(meta.label)}</option>`)
      .join("");
  document.getElementById("manual-category-select").innerHTML = optionsHtml;
  document.getElementById("edit-shelf-category").innerHTML = optionsHtml;

  const domSel = document.getElementById("add-catalog-domain-filter");
  domSel.innerHTML =
    '<option value="">Все категории</option>' +
    state.metadata.domains.map((d) => `<option value="${d.id}">${escapeHtml(d.label)}</option>`).join("");
}

async function reloadWorkspace() {
  const ws = await api("/api/workspace");
  applyWorkspaceState(ws);
  renderAll();
}

/* ==================== EVENT BINDINGS ==================== */
function bindEvents() {
  // Main 4-tab navigation
  document.querySelectorAll(".nav-tab").forEach((btn) => {
    btn.addEventListener("click", () => switchView(btn.dataset.view));
  });

  // Currency toggle (unified across entire app & persisted)
  document.querySelectorAll(".currency-btn").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const nextCur = btn.dataset.currency;
      if (nextCur === state.currency) return;
      try {
        const ws = await api("/api/workspace/currency", {
          method: "PUT",
          body: JSON.stringify({ currency: nextCur }),
        });
        applyWorkspaceState(ws);
        const cat = await api(`/api/catalog?currency=${state.currency}`);
        state.catalog = cat.products || [];
        if (state.draft) state.draft.currency = state.currency;
        renderAll();
      } catch (err) {
        showToast(err.message);
      }
    });
  });

  // Wizard controls
  document.getElementById("wizard-back-btn").addEventListener("click", () => {
    if (state.wizardStep > 1) {
      state.wizardStep -= 1;
      renderWizard();
    }
  });

  document.getElementById("wizard-skip-btn").addEventListener("click", () => {
    if (state.wizardStep < 4) {
      state.wizardStep += 1;
      renderWizard();
    }
  });

  document.getElementById("wizard-next-btn").addEventListener("click", () => {
    if (state.wizardStep === 2) {
      state.draft.concerns_text = document.getElementById("wiz-concerns")?.value.trim() || "";
    }
    if (state.wizardStep < 4) {
      state.wizardStep += 1;
      renderWizard();
    } else {
      submitWizard();
    }
  });

  document.getElementById("wizard-cancel-btn").addEventListener("click", () => {
    state.wizardOpen = false;
    renderAll();
  });

  document.getElementById("wiz-budget-input").addEventListener("input", (e) => {
    if (state.draft) {
      state.draft.budget_usd = displayNumberToUsd(e.target.value, state.currency);
    }
  });

  document.getElementById("wiz-open-add-modal-btn").addEventListener("click", openAddProductModal);
  document.getElementById("edit-wizard-btn").addEventListener("click", () => openWizard(1));
  document.getElementById("profile-edit-wizard-btn").addEventListener("click", () => openWizard(1));

  // Routine rebalance
  document.getElementById("rebalance-btn").addEventListener("click", async () => {
    if (!state.profile || !state.routine) return;
    const rawVal = document.getElementById("live-budget-input").value;
    const newUsd = displayNumberToUsd(rawVal, state.currency);
    const btn = document.getElementById("rebalance-btn");
    btn.disabled = true;
    try {
      await api("/api/routine/rebalance", {
        method: "POST",
        body: JSON.stringify({
          profile: { ...state.profile, currency: state.currency },
          new_budget_usd: newUsd,
          previous_steps: state.routine.steps,
        }),
      });
      await reloadWorkspace();
      showToast("Набор пересчитан под новый бюджет");
    } catch (err) {
      showToast(err.message);
    } finally {
      btn.disabled = false;
    }
  });

  document.getElementById("hide-diff-btn").addEventListener("click", () => {
    document.getElementById("budget-diff-box").classList.add("hidden");
  });

  // Routine filter pills
  document.querySelectorAll("#routine-filter-pills .pill").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.routineFilter = btn.dataset.rfilter;
      document.querySelectorAll("#routine-filter-pills .pill").forEach((b) => b.classList.toggle("active", b === btn));
      renderRoutineView();
    });
  });

  // Shelf controls
  document.getElementById("shelf-add-btn").addEventListener("click", openAddProductModal);
  document.querySelectorAll("#shelf-filter-pills .pill").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.shelfFilter = btn.dataset.sfilter;
      document.querySelectorAll("#shelf-filter-pills .pill").forEach((b) => b.classList.toggle("active", b === btn));
      renderShelfView();
    });
  });

  // Add Product modal controls
  document.getElementById("add-search-input").addEventListener("input", renderAddCatalogList);
  document.getElementById("add-search-input").addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      checkTypedProduct();
    }
  });
  document.getElementById("add-catalog-domain-filter").addEventListener("change", renderAddCatalogList);
  document.getElementById("add-check-btn").addEventListener("click", checkTypedProduct);
  document.getElementById("manual-save-btn").addEventListener("click", saveManualShelfItem);

  // Edit Shelf modal submit
  document.getElementById("edit-shelf-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const id = document.getElementById("edit-shelf-id").value;
    const paoRaw = document.getElementById("edit-shelf-pao").value;
    try {
      await api(`/api/shelf/${id}`, {
        method: "PATCH",
        body: JSON.stringify({
          name: document.getElementById("edit-shelf-name").value.trim(),
          category: document.getElementById("edit-shelf-category").value,
          status: document.getElementById("edit-shelf-status").value,
          in_active_routine: document.getElementById("edit-shelf-active").checked,
          opened_date: document.getElementById("edit-shelf-opened").value || null,
          pao_months: paoRaw ? Number(paoRaw) : null,
          notes: document.getElementById("edit-shelf-notes").value.trim(),
        }),
      });
      closeModal("edit-shelf-modal");
      await reloadWorkspace();
      showToast("Данные средства обновлены");
    } catch (err) {
      showToast(err.message);
    }
  });

  // Chat controls
  document.getElementById("chat-form").addEventListener("submit", (e) => {
    e.preventDefault();
    sendChatMessage(document.getElementById("chat-input").value);
  });

  document.getElementById("chat-input").addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      sendChatMessage(e.target.value);
    }
  });

  document.querySelectorAll("#chat-quick-prompts .chip").forEach((btn) => {
    btn.addEventListener("click", () => sendChatMessage(btn.dataset.prompt));
  });

  document.getElementById("chat-retry-btn").addEventListener("click", () => {
    if (state.lastFailedChatMessage) sendChatMessage(state.lastFailedChatMessage);
  });

  document.getElementById("chat-clear-btn").addEventListener("click", async () => {
    await api("/api/chat", { method: "DELETE" });
    await reloadWorkspace();
    showToast("История диалога очищена");
  });

  // Profile actions
  document.getElementById("profile-rebuild-btn").addEventListener("click", async () => {
    if (!state.profile) return;
    await api("/api/routine/generate", {
      method: "POST",
      body: JSON.stringify({ ...state.profile, currency: state.currency }),
    });
    await reloadWorkspace();
    switchView("routine");
    showToast("Рутина обновлена с учётом профиля и полки");
  });

  document.getElementById("profile-reset-btn").addEventListener("click", async () => {
    if (!confirm("Сбросить профиль, полку, текущую рутину и историю чата?")) return;
    await api("/api/workspace/reset", { method: "POST" });
    await reloadWorkspace();
    openWizard(1);
    showToast("Локальные данные сброшены");
  });

  // Demo & Diagnostics modal
  document.getElementById("open-demo-modal-btn").addEventListener("click", openDemoModal);
  document.querySelectorAll(".demo-preset-btn").forEach((btn) => {
    btn.addEventListener("click", () => applyDemoPreset(btn.dataset.preset));
  });

  // Close modals on backdrop, close button, or Escape key
  document.querySelectorAll("[data-close-modal]").forEach((el) => {
    el.addEventListener("click", () => closeModal(el.dataset.closeModal));
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      document.querySelectorAll(".modal:not(.hidden)").forEach((m) => m.classList.add("hidden"));
    }
  });
}

init();
