/* RoutineMatch AI — Russian UI, Guided 4-Step Wizard, Persistent Shelf, Single-Slot Replace & Assistant */

const WORKSPACE_STORAGE_KEY = "routinematch_workspace_id";
const AUTH_TOKEN_STORAGE_KEY = "routinematch_auth_token";
const GUEST_MODE_STORAGE_KEY = "routinematch_guest_mode";

function getWorkspaceId() {
  let id = localStorage.getItem(WORKSPACE_STORAGE_KEY);
  if (!id) {
    id = "ws-" + crypto.randomUUID();
    localStorage.setItem(WORKSPACE_STORAGE_KEY, id);
  }
  return id;
}

function getAuthToken() {
  return localStorage.getItem(AUTH_TOKEN_STORAGE_KEY) || "";
}

function setAuthToken(token) {
  if (token) {
    localStorage.setItem(AUTH_TOKEN_STORAGE_KEY, token);
    localStorage.removeItem(GUEST_MODE_STORAGE_KEY);
  } else {
    localStorage.removeItem(AUTH_TOKEN_STORAGE_KEY);
  }
}

async function api(path, options = {}) {
  const token = getAuthToken();
  const headers = {
    "X-Workspace-Id": getWorkspaceId(),
    ...(token ? { Authorization: `Bearer ${token}` } : {}),
    ...(options.headers || {}),
  };
  if (options.body && !(options.body instanceof FormData)) {
    headers["Content-Type"] = "application/json";
  }
  const res = await fetch(path, { ...options, headers });
  if (res.status === 401 && token && token === getAuthToken() && path !== "/api/auth/login") {
    setAuthToken("");
    localStorage.removeItem(GUEST_MODE_STORAGE_KEY);
    window.location.reload();
    throw new Error("Сессия завершена. Войдите повторно.");
  }
  if (!res.ok) {
    let msg = `Ошибка сервера (${res.status})`;
    try {
      const err = await res.json();
      if (typeof err.detail === "string") msg = err.detail;
      else if (Array.isArray(err.detail)) {
        const fields = {login: "логин", password: "пароль", message: "сообщение",
          budget_usd: "бюджет", new_budget_usd: "бюджет", display_name: "имя"};
        msg = err.detail.map(issue => {
          const label = fields[issue?.loc?.at(-1)] || "введённые данные";
          const min = issue?.ctx?.min_length, max = issue?.ctx?.max_length;
          if (min) return "Проверьте " + label + ". Минимум символов — " + min + ".";
          if (max) return "Проверьте " + label + ". Максимум символов — " + max + ".";
          return "Проверьте " + label + ".";
        }).join(" ");
      }
    } catch (_) {}
    throw new Error(msg);
  }
  return path === "/api/chat/stream" ? res : res.json();
}

const state = {
  metadata: null,
  catalog: [],
  currency: "KZT",
  kztRate: 500,
  fxDisclosure: "",
  llmConfigured: false,
  llmProvider: "none",
  llmModel: null,

  activeView: "routine",
  wizardOpen: false,
  wizardStep: 1,
  routineFilter: "all",
  shelfFilter: "using",

  // Persisted workspace & account data
  account: null,
  authTab: "register",
  regGenderProfile: "individual",
  displayName: "",
  avatarDataUrl: null,
  profile: null,
  routine: null,
  shelf: [],
  pinnedSlots: {},
  chat: [],
  chatSending: false,
  lastFailedChatMessage: "",

  // Visual catalog browser pagination & filters
  catalogQuery: {
    q: "",
    catValue: "",
    brand: "",
    maxPrice: "",
    sort: "default",
    offset: 0,
    limit: 12,
    totalCount: 0,
    hasMore: false,
    items: [],
    brands: [],
    loading: false,
  },

  // Draft profile during wizard
  draft: null,
};

function defaultDraft() {
  const gp = state.account?.gender_profile || "individual";
  const mappedGender = gp === "male" ? "male" : gp === "female" ? "female" : "unspecified";
  const starterDomains =
    gp === "male"
      ? ["skincare", "haircare", "bodycare", "hands_lips", "grooming"]
      : ["skincare", "haircare", "bodycare", "hands_lips"];
  return {
    display_name: state.displayName || state.account?.display_name || "",
    gender: mappedGender,
    domains: starterDomains,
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
    shaving_habit: "unknown",
    has_beard: "unknown",
    grooming_goals: [],
    fragrance_families: [],
    fragrance_intensity: "unknown",
    fragrance_occasions: [],
    uses_makeup: "unknown",
    makeup_goals: [],
    makeup_finish: "unknown",
    makeup_coverage: "unknown",
    makeup_shade_note: "",
    avoidances: [],
    concerns_text: "",
    budget_usd: 60,
  };
}

function readBudget(id, validate = true) {
  const field = document.getElementById(id);
  const max = state.currency === "KZT" ? state.kztRate * 2000 : 2000;
  field.max = String(max);
  const invalid = !Number.isFinite(field.valueAsNumber) || field.valueAsNumber < 0 || field.valueAsNumber > max;
  const note = document.getElementById(id + "-hint");
  note.textContent = (invalid && validate ? "Введите сумму" : "Допустимый бюджет") + " от 0 до " + formatMoneyFromUsd(2000);
  note.classList.toggle("budget-error", invalid && validate);
  field.setAttribute("aria-invalid", String(invalid && validate));
  return invalid ? null : displayNumberToUsd(field.value, state.currency);
}

function formatMoneyFromUsd(usd, currency = state.currency) {
  if (usd == null || Number.isNaN(Number(usd))) return currency === "KZT" ? "0 ₸" : "$0";
  if (currency === "KZT") {
    const kzt = Math.round(Number(usd) * state.kztRate);
    return `${kzt.toLocaleString("ru-RU")} ₸`;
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

const ASSISTANT_AVATAR_SVG = `
  <span class="assistant-avatar avatar-sm" aria-hidden="true">
    <svg viewBox="0 0 40 40" width="30" height="30" fill="none" xmlns="http://www.w3.org/2000/svg">
      <circle cx="20" cy="20" r="20" fill="#255243"/>
      <path d="M20 9C15.5 14 13 18.2 13 22.2C13 26.2 16.1 29.2 20 29.2C23.9 29.2 27 26.2 27 22.2C27 18.2 24.5 14 20 9Z" fill="#E8F1ED"/>
      <path d="M20 13.5V27.5" stroke="#255243" stroke-width="1.6" stroke-linecap="round"/>
      <path d="M20 20.5L23.5 17.5" stroke="#255243" stroke-width="1.5" stroke-linecap="round"/>
      <circle cx="28.5" cy="12" r="3.2" fill="#C26643"/>
    </svg>
  </span>
`;

// One line-icon per category: used on questionnaire cards and for products without a verified photo.
const DOMAIN_ICON_PATHS = {
  skincare: '<path d="M12 3.5c3 3.9 5.2 6.8 5.2 10a5.2 5.2 0 0 1-10.4 0c0-3.2 2.2-6.1 5.2-10Z"/><path d="M9.6 14a2.5 2.5 0 0 0 2.4 2.4"/>',
  haircare: '<rect x="7" y="9" width="10" height="12" rx="2.5"/><path d="M10 9V6.5h4V9M12 6.5V4h3.5M9.5 14h5"/>',
  bodycare: '<path d="M5 12h14v2.5a5 5 0 0 1-5 5h-4a5 5 0 0 1-5-5V12Z"/><path d="M3.5 12h17M8 19.2 7 21M16 19.2l1 1.8M8 8.5a1.3 1.3 0 1 0 0-.1M12.5 6a1 1 0 1 0 0-.1M15.5 9a.8.8 0 1 0 0-.1"/>',
  hands_lips: '<path d="M8 10h8l1 9.5a1.4 1.4 0 0 1-1.4 1.5H8.4A1.4 1.4 0 0 1 7 19.5L8 10Z"/><path d="M9.5 10V6.8c0-1.4 1.5-2.8 2.5-3.3 1 .5 2.5 1.900 2.500 3.300V10M10 14.500h4"/>',
  grooming: '<rect x="5" y="4" width="14" height="5" rx="1.500"/><path d="M8 6.500h8M12 9v11.500M10.500 13h3"/>',
  fragrance: '<rect x="6" y="10" width="12" height="11" rx="2.500"/><path d="M10 10V7h4v3M9.500 4.500h5V7h-5zM6 15h12"/>',
  makeup: '<path d="M9 12h6v9H9z"/><path d="M10 12V6.500L14 4v8M9 16h6"/>',
};

function domainIconSvg(domain, size = 24) {
  const paths = DOMAIN_ICON_PATHS[domain] || DOMAIN_ICON_PATHS.haircare;
  return `<svg class="domain-icon" viewBox="0 0 24 24" width="${size}" height="${size}" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${paths}</svg>`;
}

function getUserInitials(name) {
  const cleaned = (name || "").trim();
  if (!cleaned) return "Я";
  const parts = cleaned.split(/\s+/).filter(Boolean);
  if (parts.length >= 2) {
    return (parts[0][0] + parts[1][0]).toUpperCase();
  }
  return cleaned.slice(0, 2).toUpperCase();
}

function renderAvatarInner(avatarUrl, name) {
  if (avatarUrl) {
    return `<img src="${escapeHtml(avatarUrl)}" alt="${escapeHtml(name || "Аватар")}" />`;
  }
  return escapeHtml(getUserInitials(name));
}

function renderUserAvatarHtml(sizeClass = "avatar-sm") {
  return `<span class="avatar ${sizeClass}" aria-hidden="true">${renderAvatarInner(state.avatarDataUrl, state.displayName)}</span>`;
}

function renderVariantLine(item) {
  if (item.variant_label) return item.variant_label;
  if (item.size_ml) return `${item.size_ml} мл`;
  return "";
}

function renderProductThumbHtml(item, sizeClass = "", eager = false) {
  const cls = ["product-thumb", sizeClass, item.image_url ? "" : "no-photo"].filter(Boolean).join(" ");
  const loadAttr = eager ? "" : ' loading="lazy"';
  const imgTag = item.image_url
    ? `<img src="${escapeHtml(item.image_url)}" alt="${escapeHtml(item.name)}"${loadAttr} onerror="this.parentElement.classList.add('img-fallback')" />`
    : "";
  return `
    <div class="${cls}">
      ${imgTag}
      <div class="thumb-fallback">
        ${domainIconSvg(item.domain, sizeClass === "product-thumb-lg" ? 40 : 30)}
      </div>
    </div>
  `;
}

function renderStoreLinkHtml(item) {
  if (!item.product_url) return "";
  const store = item.store_name || "магазине";
  const label = item.link_type === "direct_product" ? "Посмотреть товар ↗" : `Найти в ${store} ↗`;
  const title =
    item.link_type === "direct_product"
      ? `Открыть страницу этого товара в ${store}`
      : `Поиск этой версии товара в ${store}`;
  return `<a href="${escapeHtml(item.product_url)}" target="_blank" rel="noopener noreferrer" class="btn-store" title="${escapeHtml(title)}">${escapeHtml(label)}</a>`;
}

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
      gender: "female",
      domains: ["skincare", "fragrance", "makeup"],
      routine_complexity: "minimal",
      skin_type: "combination",
      skincare_goals: ["hydration", "oil_control", "makeup_removal"],
      uses_makeup: "daily",
      fragrance_families: ["floral", "fresh"],
      fragrance_intensity: "moderate",
      fragrance_occasions: ["daily_office", "all_season"],
      makeup_goals: ["defined_eyes", "lip_color"],
      makeup_finish: "natural",
      makeup_coverage: "sheer",
      avoidances: [],
      concerns_text: "",
      budget_usd: 165,
    },
    shelf: [],
  },
  grooming_daily: {
    profile: {
      gender: "male",
      domains: ["skincare", "grooming", "haircare"],
      routine_complexity: "standard",
      skin_type: "sensitive",
      skincare_goals: ["hydration", "soothing"],
      hair_type: "straight",
      hair_traits: ["fine"],
      haircare_goals: ["heat_protection", "hair_styling"],
      shaving_habit: "face",
      has_beard: "stubble",
      grooming_goals: ["shaving_comfort", "aftershave_soothing", "beard_softening"],
      avoidances: [],
      concerns_text: "Раздражение после бритья, пользуюсь феном",
      budget_usd: 75,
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
  state.account = ws.account || null;
  if (!state.account && getAuthToken()) {
    setAuthToken("");
  }
  state.currency = ws.currency || "KZT";
  state.displayName = ws.display_name || ws.account?.display_name || ws.profile?.display_name || "";
  state.avatarDataUrl = ws.avatar_data_url || null;
  state.profile = ws.profile || null;
  state.routine = ws.routine || null;
  state.shelf = ws.shelf || [];
  state.pinnedSlots = ws.pinned_slots || {};
  state.chat = ws.chat || [];
  if (typeof ws.llm_configured === "boolean") {
    state.llmConfigured = ws.llm_configured;
  }
  if (ws.llm_provider) state.llmProvider = ws.llm_provider;
  if ("llm_model" in ws) state.llmModel = ws.llm_model;
  updateCurrencyUI();
  renderIdentityUI();
}

function renderIdentityUI() {
  const topAvatar = document.getElementById("topbar-user-avatar");
  const topName = document.getElementById("topbar-user-name");
  const shownName = state.displayName || state.account?.display_name || (state.account ? state.account.login : "Войти");
  if (topAvatar) topAvatar.innerHTML = renderAvatarInner(state.avatarDataUrl, state.displayName || state.account?.display_name || "");
  if (topName) topName.textContent = shownName;

  const profAvatar = document.getElementById("profile-avatar-preview");
  const profInput = document.getElementById("profile-name-input");
  const uploadBtn = document.getElementById("avatar-upload-btn");
  const delBtn = document.getElementById("avatar-delete-btn");
  if (profAvatar) profAvatar.innerHTML = renderAvatarInner(state.avatarDataUrl, state.displayName);
  if (profInput && document.activeElement !== profInput) {
    profInput.value = state.displayName || "";
  }
  if (uploadBtn) uploadBtn.textContent = state.avatarDataUrl ? "Заменить фото" : "Загрузить фото";
  if (delBtn) delBtn.classList.toggle("hidden", !state.avatarDataUrl);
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
    btn.innerHTML = `${domainIconSvg(dom.id)}<span class="domain-card-text"><strong>${escapeHtml(dom.label)}</strong><span>${escapeHtml(dom.hint)}</span></span>`;
    btn.addEventListener("click", () => {
      toggleInArray(state.draft.domains, dom.id);
      if (state.draft.domains.length === 0) state.draft.domains.push(dom.id);
      const index = [...grid.children].indexOf(btn);
      renderWizardStep1();
      grid.children[index].focus();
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

  // General personalization (optional): gender + independent shaving, beard & makeup habits
  const personalBox = document.createElement("div");
  personalBox.className = "subcard stack-sm";
  personalBox.innerHTML = `
    <h3>Персонализация и привычки</h3>
    <p class="muted small">Все пункты необязательны. Универсальные средства никогда не исключаются из подбора.</p>
  `;
  personalBox.appendChild(
    buildChipSection(
      "Гендер (по желанию)",
      m.genders || [],
      (id) => (d.gender || "unspecified") === id,
      (id) => {
        d.gender = id;
      }
    )
  );
  personalBox.appendChild(
    buildChipSection(
      "Бритьё",
      m.shaving_habits || [],
      (id) => (d.shaving_habit || "unknown") === id,
      (id) => {
        d.shaving_habit = id;
        if (["face", "body", "both"].includes(id) && !d.domains.includes("grooming")) {
          d.domains.push("grooming");
        }
      }
    )
  );
  personalBox.appendChild(
    buildChipSection(
      "Борода и щетина",
      m.beard_options || [],
      (id) => (d.has_beard || "unknown") === id,
      (id) => {
        d.has_beard = id;
        if (["stubble", "beard"].includes(id) && !d.domains.includes("grooming")) {
          d.domains.push("grooming");
        }
      }
    )
  );
  personalBox.appendChild(
    buildChipSection(
      "Использование макияжа",
      m.makeup_usage_options || [],
      (id) => (d.uses_makeup || "unknown") === id,
      (id) => {
        d.uses_makeup = id;
      }
    )
  );
  if (["sometimes", "daily"].includes(d.uses_makeup)) {
    const mkNote = document.createElement("p");
    mkNote.className = "helper-note";
    mkNote.textContent = "Если выбрано лицо, в вечерний уход добавится шаг снятия макияжа.";
    personalBox.appendChild(mkNote);
  }
  host.appendChild(personalBox);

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
    box.innerHTML = "<h3>Руки, губы и ноги</h3>";
    box.appendChild(buildChipSection("Что подобрать", m.hands_lips_goals, (id) => d.hands_lips_goals.includes(id), (id) => toggleInArray(d.hands_lips_goals, id)));
    host.appendChild(box);
  }

  if (d.domains.includes("grooming")) {
    const box = document.createElement("div");
    box.className = "subcard stack-sm";
    box.innerHTML = "<h3>Бритьё и борода</h3>";
    box.appendChild(
      buildChipSection(
        "Задачи ухода при бритье и для бороды",
        m.grooming_goals || [],
        (id) => (d.grooming_goals || []).includes(id),
        (id) => {
          d.grooming_goals = d.grooming_goals || [];
          toggleInArray(d.grooming_goals, id);
        }
      )
    );
    host.appendChild(box);
  }

  if (d.domains.includes("fragrance")) {
    const box = document.createElement("div");
    box.className = "subcard stack-sm";
    box.innerHTML = "<h3>Парфюмерия и ароматы</h3>";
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
    btn.setAttribute("aria-pressed", String(selected));
    btn.innerHTML = `<span class="domain-card-text"><strong>${escapeHtml(c.label)}</strong><span>${escapeHtml(c.hint)}</span></span>`;
    btn.addEventListener("click", () => {
      const index = [...grid.children].indexOf(btn);
      state.draft.routine_complexity = c.id;
      renderWizardStep4();
      grid.children[index].focus();
    });
    grid.appendChild(btn);
  }

  const budgetInput = document.getElementById("wiz-budget-input");
  budgetInput.step = "any";
  budgetInput.value = usdToDisplayNumber(state.draft.budget_usd, state.currency);
  readBudget(budgetInput.id, false);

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
      readBudget(budgetInput.id, false);
    });
    presetsHost.appendChild(btn);
  }


}

async function submitWizard() {
  const btn = document.getElementById("wizard-next-btn");
  btn.disabled = true;
  btn.textContent = "Подбираем набор...";
  try {
    state.draft.currency = state.currency;
    state.draft.concerns_text = document.getElementById("wiz-concerns")?.value.trim() || state.draft.concerns_text || "";
    const amount = readBudget("wiz-budget-input");
    if (amount === null) return;
    state.draft.budget_usd = amount;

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
async function copyShoppingList() {
  if (!state.routine) return;
  const list = buildShoppingList(state.routine, formatMoneyFromUsd);
  if (!list) {
    showToast("Список покупок пуст");
    return;
  }
  try {
    await navigator.clipboard.writeText(list);
    showToast("Список покупок скопирован");
  } catch {
    window.prompt("Скопируйте список покупок", list);
  }
}

function renderRoutineView() {
  renderWizard();
  if (state.wizardOpen || !state.routine) return;

  const r = state.routine;

  document.getElementById("save-guest-plan").classList.toggle("hidden", Boolean(state.account));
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
  document.getElementById("routine-summary-text").textContent =
    [formatMoneyFromUsd(r.total_new_spend_usd) + " из " + formatMoneyFromUsd(r.budget_usd),
     "Остаток " + formatMoneyFromUsd(r.remaining_budget_usd), "Средств:\u00a0" + r.steps.length].join(" · ");
  const spentShare = r.budget_usd > 0 ? Math.min(100, (r.total_new_spend_usd / r.budget_usd) * 100) : 0;
  document.getElementById("budget-meter-fill").style.width = `${spentShare}%`;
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
  readBudget(rebInput.id, false);
  document.getElementById("fx-disclosure-inline").textContent =
    state.currency === "KZT" ? "ориентировочный демо-курс: 1 USD ≈ 500 ₸" : "ориентир каталога в USD";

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
    ["Волосы", r.schedule?.haircare],
    ["Тело", [...(r.schedule?.body_hands || []), ...(r.schedule?.grooming || []), ...(r.schedule?.optional_extras || [])]],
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

  const tabs = document.getElementById("schedule-tabs");
  tabs.replaceChildren();
  function selectTime(index) {
    state.scheduleTime = blocks[index]?.[0];
    Array.from(schedHost.children).forEach((panel, i) => {
      panel.hidden = index !== i;
      tabs.children[i].setAttribute("aria-pressed", String(index === i));
      tabs.children[i].classList.toggle("active", index === i);
    });
  }
  blocks.forEach(([name], i) => {
    const button = document.createElement("button");
    button.className = "chip";
    button.textContent = name;
    button.onclick = () => selectTime(i);
    tabs.append(button);
  });
  selectTime(Math.max(0, blocks.findIndex(([name]) => name === state.scheduleTime)));
  schedHost.closest(".card").hidden = blocks.length === 0;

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
          : `<span class="price-strong">${formatMoneyFromUsd(s.effective_cost_usd)}</span>`;

        const typeNote = /тип (кожи|волос).*не указан/i;
        const reasons = (s.match_reasons || []).filter(reason => !typeNote.test(reason)).slice(0, 1);
        if (!reasons.length) reasons.push(isOwned ? "Уже на вашей полке" : `Шаг «${s.slot_label}» в вашем плане`);
        const limitationsHtml = (s.data_limitations || []).filter(lim => !typeNote.test(lim))
          .map((lim) => `<div class="limitation-note">${escapeHtml(lim)}</div>`)
          .join("");

        const variantLine = renderVariantLine(s);
        const storeBadge = s.store_name ? `<span class="store-pill">${escapeHtml(s.store_name)}</span>` : "";
        const storeLink = renderStoreLinkHtml(s);

        return `
          <article class="product-card ${isOwned ? "owned-card" : ""}">
            <details class="product-fold" ${window.matchMedia("(min-width: 769px)").matches ? "open" : ""}>
            <summary class="product-fold-title"><span>${escapeHtml(s.name)}</span> ${priceHtml}</summary>
            <div class="product-card-top">
              <span class="category-tag">${escapeHtml(s.domain_label || domainLabel(s.domain))} · ${escapeHtml(s.slot_label)}</span>
              <div>${statusBadge}${pinBadge}</div>
            </div>

            <div class="product-main-row">
              ${renderProductThumbHtml(s, "", true)}
              <div class="product-meta-col">
                <span class="product-brand">${escapeHtml(s.brand)}</span>
                <div class="product-name">${escapeHtml(s.name)}</div>
                ${variantLine ? `<div class="product-variant">${escapeHtml(variantLine)}</div>` : ""}
                <div class="product-price-line">${priceHtml} ${storeBadge}</div>
              </div>
            </div>

            <div class="muted small">Когда использовать: ${escapeHtml(s.usage_time)}</div>

            <ul class="reason-list">
              ${reasons.map((rs) => `<li>${escapeHtml(rs)}</li>`).join("")}
            </ul>

            ${limitationsHtml}

            <div class="product-details-drawer hidden" id="details-${escapeHtml(s.slot)}-${escapeHtml(s.product_id)}">
              <div><strong>Бренд:</strong> ${escapeHtml(s.brand)}</div>
              ${variantLine ? `<div><strong>Вариант / объём:</strong> ${escapeHtml(variantLine)}</div>` : ""}
              ${s.size_ml && s.estimated_days_supply ? `<div><strong>Расход:</strong> ${s.size_ml} мл · ориентировочно на ~${s.estimated_days_supply} дн.</div>` : ""}
              ${s.store_name ? `<div><strong>Магазин:</strong> ${escapeHtml(s.store_name)}</div>` : ""}
              <div><strong>Ключевые компоненты:</strong> ${
                s.ingredients_known
                  ? escapeHtml((state.catalog.find(p => p.id === s.product_id)?.key_ingredients_ru || s.key_ingredients || []).join(", ") || "не указаны")
                  : "состав не указан (проверка совместимости не выполнялась)"
              }</div>
              ${s.status === "owned" && s.description ? `<div>${escapeHtml(s.description)}</div>` :
                `<div>${escapeHtml(slotLabel(s.slot))} · ${escapeHtml(s.rationale || s.usage_time)}</div>`}
            </div>

            <div class="card-actions">
              ${storeLink.replace("Посмотреть товар", "Купить")}
              ${
                !isOwned
                  ? `<button type="button" class="btn-secondary btn-sm" data-action="mark-owned" data-pid="${escapeHtml(s.product_id)}">Уже есть</button>`
                  : ""
              }
              <details class="extra-actions"><summary aria-label="Ещё действия: ${escapeHtml(s.name)}" title="Ещё действия">⋯</summary>
              <div class="extra-menu">
              <button type="button" class="btn-ghost btn-sm" data-action="replace" data-slot="${escapeHtml(s.slot)}" data-pid="${escapeHtml(s.product_id)}">Заменить</button>
              ${
                !isOwned
                  ? `<button type="button" class="btn-ghost btn-sm" data-action="pin" data-slot="${escapeHtml(s.slot)}" data-pid="${escapeHtml(s.product_id)}" data-pinned="${s.is_pinned ? "1" : "0"}">${s.is_pinned ? "Открепить" : "Закрепить"}</button>`
                  : ""
              }
              <button type="button" class="btn-ghost btn-sm" data-action="dislike" data-slot="${escapeHtml(s.slot)}" data-pid="${escapeHtml(s.product_id)}" data-name="${escapeHtml(s.name)}">Не подошло</button>
              <button type="button" class="btn-ghost btn-sm" data-action="details" data-target="details-${escapeHtml(s.slot)}-${escapeHtml(s.product_id)}">Подробнее</button>
              </div></details>
            </div>
            </details>
          </article>
        `;
      })
      .join("");

    grid.querySelectorAll("[data-action]").forEach((btn) => {
      btn.addEventListener("click", () => {
        btn.closest(".extra-actions")?.removeAttribute("open");
        handleCardAction(btn);
      });
    });
  }

  // Compatibility & Notices
  const compatCard = document.getElementById("compatibility-card");
  const compatContent = document.getElementById("compatibility-content");
  const itemsHtml = [];

  for (const [domain, key, label] of [["skincare", "skin_type", "кожи"], ["haircare", "hair_type", "волос"]]) {
    if (state.profile?.domains?.includes(domain) && (!state.profile[key] || state.profile[key] === "unknown")) {
      itemsHtml.push(`<div class="plan-note">Тип ${label} не указан — подбор универсальный <button type="button" class="btn-link" data-specify>Указать</button></div>`);
    }
  }
  for (const c of r.conflicts || []) {
    itemsHtml.push(`
      <div class="alert ${c.severity === "high" ? "alert-danger" : "alert-warning"}">
        <div class="alert-title">${escapeHtml(c.title)}</div>
        <div>${escapeHtml(c.explanation)}</div>
        ${c.resolution ? `<div><strong>Что сделать:</strong> ${escapeHtml(c.resolution)}</div>` : ""}
        <div class="alert-actions">
        ${r.steps.filter(s => c.products.includes(s.name) && s.status === "recommended").map(s =>
          `<button type="button" class="btn-secondary btn-sm" data-fix="${escapeHtml(s.slot)}" data-pid="${escapeHtml(s.product_id)}" title="${escapeHtml(s.name)}">Заменить: ${escapeHtml(s.slot_label.toLowerCase())}</button>`).join("")}
        </div>
      </div>
    `);
  }
  for (const w of r.warnings || []) {
    if (w.startsWith("Неполный набор")) continue; // already shown in the banner above
    const resolved = w.startsWith("Для совместимости");
    itemsHtml.push(`<div class="${resolved ? "plan-note" : "alert alert-warning"}">${escapeHtml(w)}</div>`);
  }
  const notices = document.getElementById("plan-notices");
  notices.innerHTML = itemsHtml.join("");
  notices.querySelectorAll("[data-specify]").forEach(btn => btn.onclick = () => openWizard(2));
  notices.querySelectorAll("[data-fix]").forEach(btn => btn.onclick = () => openReplaceModal(btn.dataset.fix, btn.dataset.pid));
  itemsHtml.length = 0;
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
    const otherCost = state.routine.steps.reduce((sum, step) =>
      sum + (step.slot === slot && step.product_id === currentPid ? 0 : step.effective_cost_usd), 0);
    const alts = (data.alternatives || []).filter(alt =>
      otherCost + alt.price_usd <= state.profile.budget_usd + 1e-6);
    if (!alts.length) {
      list.innerHTML = '<p class="muted">В текущем бюджете и с этими фильтрами нет подходящих замен.</p>';
      return;
    }
    list.innerHTML = alts
      .map(
        (a) => `
        <div class="alt-card">
          <div class="product-main-row" style="flex:1;min-width:0;">
            ${renderProductThumbHtml(a, "product-thumb-sm")}
            <div class="stack-xs" style="min-width:0;flex:1;">
              <div>
                <span class="product-brand">${escapeHtml(a.brand)}</span>
                <strong style="display:block;">${escapeHtml(a.name)}</strong>
                ${renderVariantLine(a) ? `<span class="product-variant">${escapeHtml(renderVariantLine(a))}</span>` : ""}
              </div>
              <div class="muted small">${escapeHtml(a.display_price)} (${escapeHtml(a.display_delta)}) · ${escapeHtml(a.usage_time)}${
          a.store_name ? ` · ${escapeHtml(a.store_name)}` : ""
        }</div>
              <div class="small">${(a.differences || []).map(escapeHtml).join(" · ")}</div>
              ${a.match_reasons?.length ? `<div class="muted small">${a.match_reasons.map(escapeHtml).join(". ")}</div>` : ""}
              ${a.data_limitations?.length ? `<div class="limitation-note">${escapeHtml(a.data_limitations[0])}</div>` : ""}
            </div>
          </div>
          <div class="inline-actions" style="flex-shrink:0;">
            ${renderStoreLinkHtml(a)}
            <button type="button" class="btn-primary btn-sm" data-choose-alt="${escapeHtml(a.product_id)}">Выбрать</button>
          </div>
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
        )}» пока пусто. Добавьте то, что уже есть, чтобы исключить повторные покупки.</p>
        <button type="button" class="btn-secondary" id="empty-shelf-add">Добавить средство</button>
      </div>
    `;
    host.querySelector("#empty-shelf-add").onclick = () => openAddProductModal();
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
            <div class="product-main-row" style="flex:1;min-width:0;">
              ${it.product_id ? renderProductThumbHtml(it, "product-thumb-sm") : ""}
              <div style="min-width:0;flex:1;">
                <strong>${escapeHtml(it.name)}</strong>
                <div class="muted small">${escapeHtml(domainLabel(it.domain))} · ${escapeHtml(slotLabel(it.category))}${
        it.brand ? ` · ${escapeHtml(it.brand)}` : ""
      }</div>
                ${renderVariantLine(it) ? `<div class="product-variant">${escapeHtml(renderVariantLine(it))}</div>` : ""}
              </div>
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
            ${it.store_name ? `<span class="store-pill">${escapeHtml(it.store_name)}</span>` : ""}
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
            ${renderStoreLinkHtml(it)}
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

/* ==================== VISUAL CATALOG & ADD-TO-SHELF MODAL ==================== */
function openAddProductModal(initialCategoryValue = "") {
  const catVal = typeof initialCategoryValue === "string" ? initialCategoryValue : "";
  document.getElementById("add-search-input").value = "";
  document.getElementById("add-resolution-box").classList.add("hidden");
  document.getElementById("add-resolution-box").innerHTML = "";
  document.getElementById("add-manual-form").classList.add("hidden");

  const cq = state.catalogQuery;
  cq.q = "";
  cq.catValue = catVal;
  cq.brand = "";
  cq.maxPrice = "";
  cq.sort = "default";
  cq.offset = 0;

  document.getElementById("add-catalog-domain-filter").value = cq.catValue;
  document.getElementById("cat-brand-filter").value = "";
  document.getElementById("cat-price-filter").value = "";
  document.getElementById("cat-sort-filter").value = "default";

  openModal("add-product-modal");
  loadCatalogPage(false);
  document.getElementById("add-search-input").focus();
}

let _catalogDebounceTimer = null;
function scheduleCatalogReload() {
  clearTimeout(_catalogDebounceTimer);
  _catalogDebounceTimer = setTimeout(() => loadCatalogPage(false), 180);
}

async function loadCatalogPage(append = false) {
  const cq = state.catalogQuery;
  cq.q = (document.getElementById("add-search-input")?.value || "").trim();
  cq.catValue = document.getElementById("add-catalog-domain-filter")?.value || "";
  cq.brand = document.getElementById("cat-brand-filter")?.value || "";
  cq.maxPrice = (document.getElementById("cat-price-filter")?.value || "").trim();
  cq.sort = document.getElementById("cat-sort-filter")?.value || "default";

  if (!append) {
    cq.offset = 0;
    cq.items = [];
  }

  const params = new URLSearchParams();
  params.set("currency", state.currency);
  params.set("limit", String(cq.limit));
  params.set("offset", String(cq.offset));
  if (cq.sort && cq.sort !== "default") params.set("sort", cq.sort);
  if (cq.q) params.set("q", cq.q);
  if (cq.catValue.startsWith("domain:")) {
    params.set("domain", cq.catValue.slice("domain:".length));
  } else if (cq.catValue.startsWith("cat:")) {
    params.set("category", cq.catValue.slice("cat:".length));
  }
  if (document.getElementById("cat-direct-only").checked) params.set("direct_only", "true");
  if (cq.brand) params.set("brand", cq.brand);
  if (cq.maxPrice !== "" && Number(cq.maxPrice) >= 0) {
    params.set("max_price_display", String(Number(cq.maxPrice)));
  }

  const listEl = document.getElementById("add-catalog-list");
  const loadMoreBtn = document.getElementById("cat-load-more-btn");
  if (!append) {
    listEl.innerHTML = '<p class="muted small">Загружаем каталог...</p>';
  } else {
    loadMoreBtn.disabled = true;
    loadMoreBtn.textContent = "Загружаем...";
  }

  try {
    const res = await api(`/api/catalog?${params.toString()}`);
    cq.totalCount = res.total_count ?? res.count ?? 0;
    cq.hasMore = Boolean(res.has_more);
    cq.brands = res.brands || [];
    const newItems = res.products || [];
    cq.items = append ? cq.items.concat(newItems) : newItems;
    cq.offset = cq.items.length;

    syncBrandFilterOptions(cq.brands, cq.brand);
    renderAddCatalogList();
  } catch (err) {
    listEl.innerHTML = `<div class="alert alert-danger">${escapeHtml(err.message)}</div>`;
  } finally {
    loadMoreBtn.disabled = false;
  }
}

function syncBrandFilterOptions(brands, selectedBrand) {
  const sel = document.getElementById("cat-brand-filter");
  if (!sel) return;
  const opts = ['<option value="">Все бренды</option>']
    .concat(brands.map((b) => `<option value="${escapeHtml(b)}">${escapeHtml(b)}</option>`))
    .join("");
  sel.innerHTML = opts;
  if (selectedBrand && brands.includes(selectedBrand)) {
    sel.value = selectedBrand;
  } else {
    sel.value = "";
  }
}

function renderAddCatalogList() {
  const cq = state.catalogQuery;
  const list = document.getElementById("add-catalog-list");
  const countEl = document.getElementById("cat-results-count");
  const resetBtn = document.getElementById("cat-reset-filters-btn");
  const loadMoreBtn = document.getElementById("cat-load-more-btn");

  const hasFilters = Boolean(cq.q || cq.catValue || cq.brand || cq.maxPrice !== "" || cq.sort !== "default");
  if (resetBtn) resetBtn.classList.toggle("hidden", !hasFilters);

  if (countEl) {
    countEl.textContent =
      cq.totalCount > 0
        ? `Найдено товаров: ${cq.totalCount} (показано ${cq.items.length})`
        : "Найдено товаров: 0";
  }

  if (!cq.items.length) {
    list.innerHTML =
      '<p class="muted small" style="grid-column:1/-1;">По выбранным фильтрам ничего не найдено. Сбросьте фильтры или нажмите «Проверить / Своё», чтобы добавить средство вручную.</p>';
    loadMoreBtn.classList.add("hidden");
    return;
  }

  const shelfUsingIds = new Set(state.shelf.filter((s) => s.status === "using" && s.product_id).map((s) => s.product_id));

  list.innerHTML = cq.items
    .map((p) => {
      const onShelf = shelfUsingIds.has(p.id);
      const variant = renderVariantLine(p);
      return `
        <article class="catalog-card">
          ${renderProductThumbHtml(p, "product-thumb-lg")}
          <span class="category-tag">${escapeHtml(p.domain_label)} · ${escapeHtml(p.category_label)}</span>
          <span class="product-brand">${escapeHtml(p.brand)}</span>
          <div class="catalog-card-title">${escapeHtml(p.name)}</div>
          ${variant ? `<div class="product-variant">${escapeHtml(variant)}</div>` : ""}
          <div class="product-price-line">
            <span class="price-strong">${escapeHtml(p.display_price || formatMoneyFromUsd(p.price_usd))}</span>
            ${p.store_name ? `<span class="store-pill">${escapeHtml(p.store_name)}</span>` : ""}
          </div>
          <div class="catalog-card-actions">
            ${
              onShelf
                ? '<span class="status-badge badge-owned">Уже на полке</span>'
                : `<button type="button" class="btn-primary btn-sm" data-quick-add="${escapeHtml(p.id)}">+ На полку</button>`
            }
            ${renderStoreLinkHtml(p)}
          </div>
        </article>
      `;
    })
    .join("");

  list.querySelectorAll("[data-quick-add]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      await addCatalogProductToShelf(btn.dataset.quickAdd);
    });
  });

  if (cq.hasMore) {
    const remaining = Math.max(0, cq.totalCount - cq.items.length);
    loadMoreBtn.textContent = `Показать ещё (осталось ${remaining})`;
    loadMoreBtn.classList.remove("hidden");
  } else {
    loadMoreBtn.classList.add("hidden");
  }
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
  if (state.llmConfigured && state.llmProvider === "ollama") {
    banner.textContent = `Подключена локальная ИИ-модель · ответы опираются на вашу рутину и каталог; изменения только после «Применить».`;
  } else if (state.llmConfigured) {
    banner.textContent = `Подключена ИИ-модель · ответы опираются на вашу рутину и каталог; изменения только после «Применить».`;
  } else {
    banner.textContent = "ИИ-модель не подключена — работает локальный помощник по каталогу. Изменения применяются только после подтверждения.";
  }

  const box = document.getElementById("chat-messages");
  if (!state.chat.length && !state.chatSending) {
    box.innerHTML = `
      <div class="chat-row assistant">
        ${ASSISTANT_AVATAR_SVG}
        <div class="chat-bubble assistant">
          <span class="chat-source-tag">${state.llmConfigured ? `RoutineMatch AI` : "Локальный помощник по каталогу"}</span>
          Напишите мне ваши данные и бюджет (например: тип кожи/волос, нужные категории — лицо, волосы, тело, мочалка, крем для рук, бритьё — и сумму в ₸), и я подберу полный набор со ссылками на маркетплейсы. Также можно спросить «чего не хватает?» для советов или попросить обновить отдельные средства.
        </div>
      </div>
    `;
    return;
  }

  const rowsHtml = state.chat
    .map((m) => {
      if (m.role === "user") {
        return `
          <div class="chat-row user">
            <div class="chat-bubble user"><div class="chat-msg-text">${escapeHtml(m.content)}</div></div>
            ${renderUserAvatarHtml("avatar-sm")}
          </div>
        `;
      }
      const sourceLabel =
        m.ai_source === "llm_ollama"
          ? `RoutineMatch AI`
          : m.ai_source === "llm"
          ? `RoutineMatch AI`
          : m.ai_source === "llm_unavailable"
          ? "Модель недоступна · локальный расчёт"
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
            const product = a.action_type === "replace_slot" && state.catalog.find(item => item.id === a.product_id);
            const showReason = a.reason && a.reason !== headline;
            return `
              <div class="proposal-action-item">
                <strong>${escapeHtml(headline || a.reason)}</strong>
                ${a.display_delta ? `<span class="muted"> (${escapeHtml(a.display_delta)})</span>` : ""}
                ${product ? renderStoreLinkHtml(product) : ""}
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
        <div class="chat-row assistant">
          ${ASSISTANT_AVATAR_SVG}
          <div class="chat-bubble assistant">
            <span class="chat-source-tag">${escapeHtml(sourceLabel)}</span>
            <div class="chat-msg-text">${escapeHtml(m.content)}</div>
            ${proposalHtml}
          </div>
        </div>
      `;
    })
    .join("");

  const typingHtml = state.chatSending
    ? `
      <div class="chat-row assistant">
        ${ASSISTANT_AVATAR_SVG}
        <div class="chat-bubble assistant typing">
          <span id="chat-preview"></span>
          <div class="chat-progress">Готовлю ответ · <span id="chat-clock">0</span> с
          <button type="button" class="btn-secondary" id="chat-stop">Остановить</button></div>
        </div>
      </div>
    `
    : "";

  box.innerHTML = rowsHtml + typingHtml;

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
        if (btn.dataset.decision === "apply" && state.routine) {
          state.wizardOpen = false;
        }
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
  if (!trimmed || state.chatSending) return;

  const sendBtn = document.getElementById("chat-send-btn");
  const errBar = document.getElementById("chat-error-bar");
  const inputEl = document.getElementById("chat-input");
  errBar.classList.add("hidden");
  sendBtn.disabled = true;
  state.chatSending = true;
  state.lastFailedChatMessage = "";

  // Optimistically display user message + typing bubble while waiting for real LLM
  const tempUserMsg = { id: "temp-user", role: "user", content: trimmed, ai_source: "user" };
  state.chat.push(tempUserMsg);
  inputEl.value = "";
  renderChatView();

  const controller = new AbortController();
  const started = Date.now();
  const timer = setInterval(() => {
    const clock = document.getElementById("chat-clock");
    if (clock) clock.textContent = Math.floor((Date.now() - started) / 1000);
  }, 1000);
  const stop = e => { if (e.target.closest("#chat-stop")) controller.abort(); };
  document.addEventListener("click", stop);
  try {
    const response = await api("/api/chat/stream", {
      method: "POST", signal: controller.signal, body: JSON.stringify({ message: trimmed }),
    });
    const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
    let buffer = "", res, preview = "";
    while (true) {
      const {done, value} = await reader.read();
      if (done) break;
      const lines = (buffer + value).split("\n");
      buffer = lines.pop();
      for (const line of lines) {
        if (!line) continue;
        const part = JSON.parse(line);
        if (part.error) throw new Error("assistant");
        if (part.delta) {
          preview += part.delta;
          const target = document.getElementById("chat-preview");
          if (target) target.textContent = preview;
        }
        if (part.done) res = part.done;
      }
    }
    if (!res) throw new Error("stream");
    state.llmConfigured = Boolean(res.llm_configured);
    if (res.llm_provider) state.llmProvider = res.llm_provider;
    if ("llm_model" in res) state.llmModel = res.llm_model;

    // Replace optimistic message with persisted pair
    state.chat = state.chat.filter((m) => m.id !== "temp-user");
    state.chat.push(res.user_message, res.assistant_message);
  } catch (err) {
    state.chat = state.chat.filter((m) => m.id !== "temp-user");
    state.lastFailedChatMessage = trimmed;
    document.getElementById("chat-error-text").textContent = controller.signal.aborted
      ? "Ответ остановлен." : "Не удалось получить ответ. Проверьте подключение и повторите запрос.";
    errBar.classList.remove("hidden");
  } finally {
    clearInterval(timer);
    document.removeEventListener("click", stop);
    state.chatSending = false;
    sendBtn.disabled = false;
    renderChatView();
  }
}

/* ==================== PROFILE VIEW & AVATAR CROPPER ==================== */
function lookupMetaLabel(listKey, id, fallback = "Не указано") {
  if (!id || id === "unknown" || id === "unspecified") return fallback;
  return state.metadata?.[listKey]?.find((x) => x.id === id)?.label || id;
}

function renderAccountCard() {
  const card = document.getElementById("profile-account-card");
  if (!card) return;
  if (!state.account) {
    card.innerHTML = `
      <div class="account-card-head">
        <div>
          <div class="field-label" style="margin-bottom:2px;">Личный аккаунт</div>
          <p class="muted small" style="margin:0;">Вы используете гостевую локальную сессию. Войдите или зарегистрируйтесь, чтобы закрепить данные за личным аккаунтом.</p>
        </div>
        <div class="inline-actions">
          <button type="button" id="profile-open-register-btn" class="btn-primary btn-sm">Регистрация</button>
          <button type="button" id="profile-open-login-btn" class="btn-secondary btn-sm">Войти</button>
        </div>
      </div>
    `;
    card.querySelector("#profile-open-register-btn")?.addEventListener("click", () => openAuthModal("register"));
    card.querySelector("#profile-open-login-btn")?.addEventListener("click", () => openAuthModal("login"));
    return;
  }

  const acc = state.account;
  const modes = [
    { id: "male", label: "Мужской" },
    { id: "female", label: "Женский" },
    { id: "individual", label: "Индивидуальный" },
  ];
  const modeChips = modes
    .map(
      (m) => `
      <button type="button" class="chip ${acc.gender_profile === m.id ? "selected" : ""}" data-switch-gprofile="${m.id}" aria-pressed="${acc.gender_profile === m.id}">
        ${escapeHtml(m.label)}
      </button>
    `
    )
    .join("");

  card.innerHTML = `
    <div class="account-card-head">
      <div>
        <div class="field-label" style="margin-bottom:4px;">Личный аккаунт</div>
        <div class="inline-actions" style="gap:8px;align-items:center;">
          <strong>${escapeHtml(acc.login)}</strong>
          <span class="account-pill-meta">Профиль: ${escapeHtml(acc.gender_profile_label)}</span>
        </div>
      </div>
      <button type="button" id="profile-logout-btn" class="btn-secondary btn-sm">Выйти из аккаунта</button>
    </div>
    <div class="field-block">
      <span class="field-label">Вариант профиля</span>
      <div class="chip-grid">${modeChips}</div>
    </div>
    <details>
      <summary style="cursor:pointer">Сменить пароль</summary>
      <form id="password-change" class="field-block">
        <label>Текущий пароль<input name="current" type="password" autocomplete="current-password" required maxlength="128"></label>
        <label>Новый пароль (от 6 символов)<input name="next" type="password" autocomplete="new-password" required minlength="6" maxlength="128"></label>
        <label>Повторите новый пароль<input name="repeat" type="password" autocomplete="new-password" required maxlength="128"></label>
        <button class="btn-secondary" type="submit">Сохранить и выйти на всех устройствах</button>
        <span role="alert"></span>
      </form>
    </details>
  `;

  card.querySelector("#password-change").addEventListener("submit", async (event) => {
    event.preventDefault();
    const form = event.currentTarget;
    const { current, next, repeat } = form.elements;
    const error = form.querySelector("[role=alert]");
    if (next.value !== repeat.value) {
      error.textContent = "Пароли не совпадают.";
      return;
    }
    const button = form.querySelector("button");
    button.disabled = true;
    try {
      await api("/api/auth/password", {
        method: "POST",
        body: JSON.stringify({ current_password: current.value, new_password: next.value }),
      });
      setAuthToken("");
      localStorage.removeItem(GUEST_MODE_STORAGE_KEY);
      window.location.reload();
    } catch (err) {
      error.textContent = err.message;
      button.disabled = false;
    }
  });
  card.querySelector("#profile-logout-btn")?.addEventListener("click", logoutAccount);
  card.querySelectorAll("[data-switch-gprofile]").forEach((btn) => {
    btn.addEventListener("click", () => switchAccountProfileMode(btn.dataset.switchGprofile));
  });
}

function openAuthModal(tab = "register") {
  state.authTab = tab;
  setAuthTab(tab);
  const errBox = document.getElementById("auth-error-box");
  if (errBox) {
    errBox.textContent = "";
    errBox.classList.add("hidden");
  }
  openModal("auth-modal");
}

function setAuthTab(tab) {
  state.authTab = tab;
  document.querySelectorAll(".auth-tab").forEach((btn) => {
    const active = btn.dataset.authTab === tab;
    btn.classList.toggle("active", active);
    btn.setAttribute("aria-selected", String(active));
  });
  document.getElementById("auth-register-form")?.classList.toggle("hidden", tab !== "register");
  document.getElementById("auth-login-form")?.classList.toggle("hidden", tab !== "login");
}

function showAuthError(msg) {
  const errBox = document.getElementById("auth-error-box");
  if (!errBox) return;
  errBox.textContent = msg;
  errBox.classList.remove("hidden");
}

async function submitRegister(e) {
  e.preventDefault();
  const displayName = document.getElementById("reg-name").value.trim();
  const login = document.getElementById("reg-login").value.trim();
  const password = document.getElementById("reg-password").value;
  const btn = document.getElementById("reg-submit-btn");
  btn.disabled = true;
  document.getElementById("auth-error-box")?.classList.add("hidden");
  try {
    const res = await api("/api/auth/register", {
      method: "POST",
      body: JSON.stringify({
        login,
        password,
        display_name: displayName,
        gender_profile: state.regGenderProfile,
      }),
    });
    localStorage.removeItem(WORKSPACE_STORAGE_KEY);
    setAuthToken(res.token);
    applyWorkspaceState(res.workspace);
    closeModal("auth-modal");
    if (!state.routine) {
      openWizard(1);
    } else {
      state.wizardOpen = false;
      renderAll();
    }
    showToast(`Аккаунт создан: ${res.user.display_name} (${res.user.gender_profile_label})`);
  } catch (err) {
    showAuthError(err.message);
  } finally {
    btn.disabled = false;
  }
}

async function submitLogin(e) {
  e.preventDefault();
  const login = document.getElementById("login-identifier").value.trim();
  const password = document.getElementById("login-password").value;
  const btn = document.getElementById("login-submit-btn");
  btn.disabled = true;
  document.getElementById("auth-error-box")?.classList.add("hidden");
  try {
    const res = await api("/api/auth/login", {
      method: "POST",
      body: JSON.stringify({ login, password }),
    });
    setAuthToken(res.token);
    applyWorkspaceState(res.workspace);
    closeModal("auth-modal");
    if (!state.routine) {
      openWizard(1);
    } else {
      state.wizardOpen = false;
      switchView("routine");
      renderAll();
    }
    showToast(`С возвращением, ${res.user.display_name}!`);
  } catch (err) {
    showAuthError(err.message);
  } finally {
    btn.disabled = false;
  }
}

async function logoutAccount() {
  try {
    await api("/api/auth/logout", { method: "POST" });
  } catch (_) {}
  setAuthToken("");
  localStorage.removeItem(GUEST_MODE_STORAGE_KEY);
  state.account = null;
  await reloadWorkspace();
  openAuthModal("login");
  showToast("Вы вышли из аккаунта");
}

async function switchAccountProfileMode(mode) {
  if (!state.account || state.account.gender_profile === mode) return;
  try {
    const res = await api("/api/auth/profile-mode", {
      method: "PATCH",
      body: JSON.stringify({ gender_profile: mode }),
    });
    applyWorkspaceState(res.workspace);
    renderAll();
    showToast(`Вариант профиля обновлён: ${res.user.gender_profile_label}`);
  } catch (err) {
    showToast(err.message);
  }
}

function renderProfileView() {
  renderIdentityUI();
  renderAccountCard();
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
  const genderLabel = lookupMetaLabel("genders", p.gender, "Не указан");
  const shavingLabel = lookupMetaLabel("shaving_habits", p.shaving_habit, "Не указано");
  const beardLabel = lookupMetaLabel("beard_options", p.has_beard, "Не указано");
  const makeupLabel = lookupMetaLabel("makeup_usage_options", p.uses_makeup, "Не указано");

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
        <div class="field-label">Гендер (мягкий учёт)</div>
        <strong>${escapeHtml(genderLabel)}</strong>
      </div>
      <div class="subcard">
        <div class="field-label">Бритьё и борода</div>
        <strong>${escapeHtml(shavingLabel)} · ${escapeHtml(beardLabel)}</strong>
      </div>
      <div class="subcard">
        <div class="field-label">Использование макияжа</div>
        <strong>${escapeHtml(makeupLabel)}</strong>
      </div>
      <div class="subcard">
        <div class="field-label">Фильтры ограничений</div>
        <strong>${escapeHtml(avLabels || "Не заданы")}</strong>
      </div>
    </div>
    ${p.concerns_text ? `<div class="subcard"><div class="field-label">Комментарий</div><p>${escapeHtml(p.concerns_text)}</p></div>` : ""}
  `;
}

const cropper = {
  img: null,
  zoom: 1,
  offsetX: 0,
  offsetY: 0,
  dragging: false,
  lastX: 0,
  lastY: 0,
};

function drawCropCanvas() {
  const canvas = document.getElementById("avatar-crop-canvas");
  if (!canvas || !cropper.img) return;
  const ctx = canvas.getContext("2d");
  const size = canvas.width;
  const img = cropper.img;

  const baseScale = Math.max(size / img.naturalWidth, size / img.naturalHeight);
  const scale = baseScale * cropper.zoom;
  const drawW = img.naturalWidth * scale;
  const drawH = img.naturalHeight * scale;

  const maxOffX = Math.max(0, (drawW - size) / 2);
  const maxOffY = Math.max(0, (drawH - size) / 2);
  cropper.offsetX = Math.max(-maxOffX, Math.min(maxOffX, cropper.offsetX));
  cropper.offsetY = Math.max(-maxOffY, Math.min(maxOffY, cropper.offsetY));

  const x = (size - drawW) / 2 + cropper.offsetX;
  const y = (size - drawH) / 2 + cropper.offsetY;

  ctx.clearRect(0, 0, size, size);
  ctx.fillStyle = "#f2ede4";
  ctx.fillRect(0, 0, size, size);
  ctx.drawImage(img, x, y, drawW, drawH);
}

function openAvatarCropper(file) {
  if (!file) return;
  if (!/^image\/(jpeg|png|webp)$/i.test(file.type)) {
    showToast("Выберите изображение в формате JPG, PNG или WebP");
    return;
  }
  const reader = new FileReader();
  reader.onload = () => {
    const img = new Image();
    img.onload = () => {
      cropper.img = img;
      cropper.zoom = 1;
      cropper.offsetX = 0;
      cropper.offsetY = 0;
      const slider = document.getElementById("avatar-crop-zoom");
      slider.value = "1";
      document.getElementById("avatar-crop-zoom-val").textContent = "100%";
      openModal("avatar-crop-modal");
      drawCropCanvas();
    };
    img.onerror = () => showToast("Не удалось прочитать изображение");
    img.src = reader.result;
  };
  reader.readAsDataURL(file);
}

async function saveCroppedAvatar() {
  const canvas = document.getElementById("avatar-crop-canvas");
  if (!canvas || !cropper.img) return;
  drawCropCanvas();
  const dataUrl = canvas.toDataURL("image/jpeg", 0.86);
  const btn = document.getElementById("avatar-crop-save-btn");
  btn.disabled = true;
  try {
    const res = await api("/api/workspace/identity", {
      method: "PUT",
      body: JSON.stringify({ avatar_data_url: dataUrl }),
    });
    state.avatarDataUrl = res.avatar_data_url;
    closeModal("avatar-crop-modal");
    renderIdentityUI();
    renderChatView();
    showToast("Фотография профиля сохранена");
  } catch (err) {
    showToast(err.message);
  } finally {
    btn.disabled = false;
  }
}

async function saveProfileName() {
  const input = document.getElementById("profile-name-input");
  const name = (input?.value || "").trim().slice(0, 60);
  try {
    const res = await api("/api/workspace/identity", {
      method: "PUT",
      body: JSON.stringify({ display_name: name }),
    });
    state.displayName = res.display_name || "";
    if (state.profile) state.profile.display_name = state.displayName;
    renderIdentityUI();
    renderChatView();
    showToast(state.displayName ? `Имя сохранено: ${state.displayName}` : "Имя очищено");
  } catch (err) {
    showToast(err.message);
  }
}

async function deleteProfileAvatar() {
  try {
    await api("/api/workspace/identity", {
      method: "PUT",
      body: JSON.stringify({ remove_avatar: true }),
    });
    state.avatarDataUrl = null;
    renderIdentityUI();
    renderChatView();
    showToast("Фотография удалена — показаны инициалы");
  } catch (err) {
    showToast(err.message);
  }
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
  diagInfo.textContent += " · Чат: " + (state.llmModel || "каталог");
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
const dialogs = new Map();
function dialogControls(modal) {
  return [...modal.querySelectorAll("button, input, textarea, select, a[href], [tabindex]")]
    .filter(el => !el.disabled && el.tabIndex >= 0 && el.getClientRects().length);
}

function openModal(id) {
  const modal = document.getElementById(id);
  if (!dialogs.has(modal)) dialogs.set(modal, document.activeElement);
  modal.classList.remove("hidden");
  modal.tabIndex = -1;
  document.body.classList.add("dialog-open");
  (dialogControls(modal)[0] || modal).focus();
}

function closeModal(id) {
  const modal = document.getElementById(id);
  const opener = dialogs.get(modal);
  dialogs.delete(modal);
  modal.classList.add("hidden");
  if (!dialogs.size) document.body.classList.remove("dialog-open");
  opener?.focus();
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
  const domGroup = state.metadata.domains
    .map((d) => `<option value="domain:${d.id}">${escapeHtml(d.label)} (все)</option>`)
    .join("");
  const slotGroup = slotEntries
    .map(([k, meta]) => `<option value="cat:${k}">${escapeHtml(meta.label)}</option>`)
    .join("");
  domSel.innerHTML =
    '<option value="">Все категории</option>' +
    `<optgroup label="По разделам">${domGroup}</optgroup>` +
    `<optgroup label="По типу средства">${slotGroup}</optgroup>`;
}

async function reloadWorkspace() {
  const ws = await api("/api/workspace");
  applyWorkspaceState(ws);
  renderAll();
}

/* ==================== EVENT BINDINGS ==================== */
function bindEvents() {
  // Topbar user chip -> Profile or Auth modal
  document.getElementById("topbar-user-btn")?.addEventListener("click", () => {
    if (!state.account) {
      openAuthModal("register");
    } else {
      switchView("profile");
    }
  });

  // Auth modal bindings
  document.querySelectorAll(".auth-tab").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.getElementById("auth-error-box")?.classList.add("hidden");
      setAuthTab(btn.dataset.authTab);
    });
  });
  document.querySelectorAll("#reg-gender-cards .gender-card").forEach((card) => {
    card.addEventListener("click", () => {
      state.regGenderProfile = card.dataset.gprofile;
      document.querySelectorAll("#reg-gender-cards .gender-card").forEach((c) => {
        const active = c === card;
        c.classList.toggle("selected", active);
        c.setAttribute("aria-pressed", String(active));
      });
    });
  });
  document.getElementById("auth-register-form")?.addEventListener("submit", submitRegister);
  document.getElementById("auth-login-form")?.addEventListener("submit", submitLogin);
  document.getElementById("auth-guest-btn")?.addEventListener("click", () => {
    localStorage.setItem(GUEST_MODE_STORAGE_KEY, "1");
    closeModal("auth-modal");
  });
  document.getElementById("auth-modal-backdrop")?.addEventListener("click", () => {
    localStorage.setItem(GUEST_MODE_STORAGE_KEY, "1");
    closeModal("auth-modal");
  });

  // Wizard shortcut to AI chat
  document.getElementById("wizard-goto-chat-btn")?.addEventListener("click", () => {
    switchView("chat");
    document.getElementById("chat-input")?.focus();
  });

  // Open catalog button on Routine dashboard
  document.getElementById("open-catalog-btn")?.addEventListener("click", () => openAddProductModal());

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
    const value = readBudget(e.target.id);
    if (state.draft && value !== null) state.draft.budget_usd = value;
  });

  document.getElementById("wiz-open-add-modal-btn").addEventListener("click", openAddProductModal);
  document.getElementById("edit-wizard-btn").addEventListener("click", () => openWizard(1));
  document.getElementById("profile-edit-wizard-btn").addEventListener("click", () => openWizard(1));

  document.getElementById("live-budget-input").addEventListener("input", e => readBudget(e.target.id));
  // Routine rebalance
  document.getElementById("rebalance-btn").addEventListener("click", async () => {
    if (!state.profile || !state.routine) return;
    const newUsd = readBudget("live-budget-input");
    if (newUsd === null) return;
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

  // Add Product & Visual Catalog modal controls
  document.getElementById("add-search-input").addEventListener("input", scheduleCatalogReload);
  document.getElementById("add-search-input").addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      checkTypedProduct();
    }
  });
  document.getElementById("cat-direct-only").addEventListener("change", () => loadCatalogPage(false));
  document.getElementById("add-catalog-domain-filter").addEventListener("change", () => loadCatalogPage(false));
  document.getElementById("cat-brand-filter").addEventListener("change", () => loadCatalogPage(false));
  document.getElementById("cat-price-filter").addEventListener("input", scheduleCatalogReload);
  document.getElementById("cat-sort-filter").addEventListener("change", () => loadCatalogPage(false));
  document.getElementById("cat-load-more-btn").addEventListener("click", () => loadCatalogPage(true));
  document.getElementById("cat-reset-filters-btn").addEventListener("click", () => {
    document.getElementById("add-search-input").value = "";
    document.getElementById("cat-direct-only").checked = false;
    document.getElementById("add-catalog-domain-filter").value = "";
    document.getElementById("cat-brand-filter").value = "";
    document.getElementById("cat-price-filter").value = "";
    document.getElementById("cat-sort-filter").value = "default";
    loadCatalogPage(false);
  });
  document.getElementById("add-check-btn").addEventListener("click", checkTypedProduct);
  document.getElementById("manual-save-btn").addEventListener("click", saveManualShelfItem);

  // Profile Identity & Avatar Cropper bindings
  document.getElementById("profile-save-name-btn")?.addEventListener("click", saveProfileName);
  document.getElementById("profile-name-input")?.addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      saveProfileName();
    }
  });
  document.getElementById("avatar-upload-btn")?.addEventListener("click", () => {
    const fileInput = document.getElementById("avatar-file-input");
    fileInput.value = "";
    fileInput.click();
  });
  document.getElementById("avatar-file-input")?.addEventListener("change", (e) => {
    const file = e.target.files?.[0];
    if (file) openAvatarCropper(file);
  });
  document.getElementById("avatar-delete-btn")?.addEventListener("click", deleteProfileAvatar);
  document.getElementById("avatar-crop-save-btn")?.addEventListener("click", saveCroppedAvatar);
  document.getElementById("avatar-crop-zoom")?.addEventListener("input", (e) => {
    cropper.zoom = Number(e.target.value) || 1;
    document.getElementById("avatar-crop-zoom-val").textContent = `${Math.round(cropper.zoom * 100)}%`;
    drawCropCanvas();
  });

  const cropStage = document.querySelector(".cropper-stage");
  if (cropStage) {
    cropStage.addEventListener("pointerdown", (e) => {
      cropper.dragging = true;
      cropper.lastX = e.clientX;
      cropper.lastY = e.clientY;
      cropStage.setPointerCapture?.(e.pointerId);
    });
    cropStage.addEventListener("pointermove", (e) => {
      if (!cropper.dragging) return;
      cropper.offsetX += e.clientX - cropper.lastX;
      cropper.offsetY += e.clientY - cropper.lastY;
      cropper.lastX = e.clientX;
      cropper.lastY = e.clientY;
      drawCropCanvas();
    });
    const endDrag = () => { cropper.dragging = false; };
    cropStage.addEventListener("pointerup", endDrag);
    cropStage.addEventListener("pointercancel", endDrag);
  }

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
  document.getElementById("save-guest-plan").onclick = () => openAuthModal("register");
  document.getElementById("copy-shopping-list").addEventListener("click", copyShoppingList);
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
  // Card menus close on an outside click or Escape
  document.addEventListener("click", (e) => {
    document.querySelectorAll(".extra-actions[open]").forEach((menu) => {
      if (!menu.contains(e.target)) menu.removeAttribute("open");
    });
  });
  document.addEventListener("keydown", (e) => {
    const modal = [...dialogs.keys()].at(-1);
    if (!modal && e.key === "Escape") {
      const menu = document.querySelector(".extra-actions[open]");
      menu?.removeAttribute("open");
      menu?.querySelector("summary").focus();
    }
    if (!modal) return;
    if (e.key === "Escape") {
      e.preventDefault();
      closeModal(modal.id);
    } else if (e.key === "Tab") {
      const controls = dialogControls(modal);
      const index = controls.indexOf(document.activeElement);
      if (index < 0 || (e.shiftKey ? index === 0 : index === controls.length - 1)) {
        e.preventDefault();
        (controls.at(e.shiftKey ? -1 : 0) || modal).focus();
      }
    }
  });
}

window.matchMedia("(min-width: 769px)").addEventListener("change", event => {
  if (event.matches) document.querySelectorAll(".product-fold").forEach(fold => fold.open = true);
});
init();
