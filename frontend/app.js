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
  finished: "Закончилось",
  disliked: "Не подошло",
};

/* Every product is drawn as plain packaging on a 100×150 grid, standing on the bottom edge.
   .b is the body, .k the cap, .l the label. Colours come from the category tone in CSS. */
const PACK_SHAPES = {
  tube: '<path class="b" d="M24 30h52l-9 101H33z"/><path class="k" d="M23 22h54v9H23zM33 131h34v15a4 4 0 0 1-4 4H37a4 4 0 0 1-4-4z"/><path class="l" d="M37 56h26v34H37z"/>',
  pump: '<path class="k" d="M39 14h30a4 4 0 0 1 4 4v4H53v14h7v12H40V36h7V22h-8z"/><rect class="b" x="24" y="48" width="52" height="102" rx="11"/><rect class="l" x="34" y="78" width="32" height="42" rx="3"/>',
  bottle: '<rect class="k" x="37" y="12" width="26" height="24" rx="4"/><rect class="b" x="26" y="36" width="48" height="114" rx="13"/><rect class="l" x="35" y="70" width="30" height="46" rx="3"/>',
  tottle: '<path class="b" d="M26 22a8 8 0 0 1 8-8h32a8 8 0 0 1 8 8l-4 106H30z"/><path class="k" d="M29 128h42v16a6 6 0 0 1-6 6H35a6 6 0 0 1-6-6z"/><rect class="l" x="36" y="44" width="28" height="46" rx="3"/>',
  jar: '<rect class="k" x="15" y="80" width="70" height="22" rx="5"/><path class="b" d="M19 102h62v34a14 14 0 0 1-14 14H33a14 14 0 0 1-14-14z"/><rect class="l" x="33" y="114" width="34" height="18" rx="3"/>',
  dropper: '<path class="k" d="M43 28a7 7 0 0 1 14 0v14h7v18H36V42h7z"/><rect class="b" x="28" y="60" width="44" height="90" rx="9"/><rect class="l" x="36" y="84" width="28" height="38" rx="3"/>',
  cylinder: '<rect class="k" x="33" y="16" width="34" height="24" rx="3"/><rect class="b" x="26" y="40" width="48" height="110" rx="7"/><rect class="l" x="26" y="74" width="48" height="40"/>',
  spray: '<path class="k" d="M36 16h24a5 5 0 0 1 5 5v3h7v7h-7v5h-7v9H42v-9h-6z"/><rect class="b" x="30" y="45" width="40" height="105" rx="10"/><rect class="l" x="37" y="76" width="26" height="42" rx="3"/>',
  can: '<path class="k" d="M30 50V34c0-11 9-18 20-18s20 7 20 18v16z"/><rect class="b" x="28" y="52" width="44" height="98" rx="5"/><rect class="l" x="28" y="84" width="44" height="34"/>',
  rollon: '<path class="k" d="M30 96V74c0-11 9-18 20-18s20 7 20 18v22z"/><rect class="b" x="27" y="98" width="46" height="52" rx="10"/><rect class="l" x="36" y="112" width="28" height="18" rx="3"/>',
  stick: '<rect class="k" x="38" y="66" width="24" height="44" rx="5"/><rect class="b" x="36" y="110" width="28" height="40" rx="4"/><rect class="l" x="36" y="122" width="28" height="12"/>',
  perfume: '<rect class="k" x="38" y="56" width="24" height="24" rx="3"/><rect class="b" x="19" y="82" width="62" height="68" rx="9"/><rect class="l" x="35" y="104" width="30" height="24" rx="2"/>',
  lipstick: '<path class="b" d="M41 92V70l18-14v36z"/><path class="l" d="M39 92h22v16H39z"/><rect class="k" x="36" y="108" width="28" height="42" rx="3"/>',
  mascara: '<rect class="k" x="41" y="30" width="18" height="58" rx="5"/><rect class="b" x="40" y="90" width="20" height="60" rx="5"/><rect class="l" x="40" y="108" width="20" height="18"/>',
  foundation: '<rect class="k" x="36" y="44" width="28" height="36" rx="3"/><rect class="b" x="28" y="82" width="44" height="68" rx="8"/><rect class="l" x="37" y="102" width="26" height="26" rx="2"/>',
  sunscreen: '<rect class="k" x="36" y="32" width="28" height="20" rx="4"/><rect class="b" x="25" y="52" width="50" height="98" rx="18"/><circle class="l" cx="50" cy="98" r="14"/>',
  sponge: '<path class="line" d="M50 80C36 60 40 34 50 34s14 26 0 46"/><path class="b" d="M50 76c8 0 11 6 17 8s13 3 15 10-1 11 0 17-1 14-8 17-9 8-15 12-12 2-18 2-13-1-17-7-11-6-13-13 2-11 2-17 0-14 7-17 10-4 15-8 9-4 15-4z"/><circle class="l" cx="40" cy="104" r="5"/><circle class="l" cx="60" cy="112" r="6"/><circle class="l" cx="46" cy="126" r="4"/>',
};
const PACK_BY_CATEGORY = {
  makeup_remover: "cylinder", cleanser: "tube", toner_exfoliant: "cylinder", serum_treatment: "dropper", moisturizer: "jar", sunscreen: "sunscreen",
  shampoo: "bottle", conditioner: "tottle", hair_treatment: "jar", heat_protectant: "spray", hair_styling: "can",
  body_cleanser: "pump", bath_tools: "sponge", body_moisturizer: "pump", deodorant: "rollon", body_treatment: "jar",
  lip_balm: "stick", hand_cream: "tube", foot_care: "tube",
  shaving_prep: "can", aftershave: "perfume", beard_care: "dropper",
  fragrance: "perfume", base_makeup: "foundation", brow_lash: "mascara", lip_makeup: "lipstick",
};
// Larger volumes are drawn slightly taller, so a 750 ml bottle reads as the big one.
function packScale(item) {
  const size = Number(item.size_ml) || 0;
  if (size < 60) return 0.86;
  return Math.min(1.08, 0.8 + Math.log10(size) * 0.1);
}
// Volume and name refine the default shape: big cleansers have a pump, spray deodorants are cans.
function packShape(item) {
  const category = item.category || item.slot;
  const size = Number(item.size_ml) || 0;
  const name = (item.name || "").toLowerCase();
  if (category === "deodorant") return /спрей/.test(name) || size >= 100 ? "can" : /стик/.test(name) ? "stick" : "rollon";
  if (category === "cleanser" && size >= 230) return "pump";
  if (category === "moisturizer" && /lotion|лосьон/.test(name)) return "pump";
  if (category === "body_cleanser" && size > 0 && size < 300) return "tottle";
  if (category === "body_moisturizer" && size > 0 && size < 150) return "tube";
  if (category === "sunscreen" && /крем|cream/.test(name)) return "tube";
  if (category === "aftershave" && /крем/.test(name)) return "tube";
  return PACK_BY_CATEGORY[category] || "bottle";
}
function renderPack(item) {
  const shape = PACK_SHAPES[packShape(item)];
  return `<svg class="pack tone-${escapeHtml(item.domain || "skincare")}" style="--scale:${packScale(item).toFixed(2)}" viewBox="0 0 100 150" aria-hidden="true">${shape}</svg>`;
}
function renderPackTile(item, cls = "") {
  return `<span class="pack-tile tone-${escapeHtml(item.domain || "skincare")} ${cls}">${renderPack(item)}</span>`;
}

/* Products standing on one line, left to right in the order of use. */
function renderShelfRow(items) {
  return items.map((it) => `
    <li>
      <span class="shelf-stand">${renderPack(it)}</span>
      <span class="shelf-name">${escapeHtml(it.name)}</span>
      <span class="shelf-note">${escapeHtml(it.note || "")}</span>
    </li>`).join("");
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


function renderVariantLine(item) {
  if (item.variant_label) return item.variant_label.replaceAll(" · ", ", ");
  if (item.size_ml) return `${item.size_ml} мл`;
  return "";
}

function renderPhoto(item) {
  if (!item.image_url) return "";
  return `<img class="product-photo" src="${escapeHtml(item.image_url)}" alt="Фото: ${escapeHtml(item.name)}" loading="lazy" onerror="this.remove()" />`;
}

function renderStoreLinkHtml(item, cls = "btn-secondary btn-sm") {
  if (!item.product_url) return "";
  const store = item.store_name || "магазине";
  const direct = item.link_type === "direct_product";
  const title = direct ? `Страница товара в ${store}, откроется в новой вкладке` : `Поиск в ${store}, откроется в новой вкладке`;
  return `<a href="${escapeHtml(item.product_url)}" target="_blank" rel="noopener noreferrer" class="${cls}" title="${escapeHtml(title)}">${direct ? "Купить" : "Найти"}</a>`;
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

    state.wizardOpen = false;
    renderAll();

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

/* ==================== START SCREEN ==================== */
const START_SHELF_IDS = ["sk-cln-12", "sk-moi-12", "sk-spf-09", "hr-shp-11", "hr-cnd-12", "bd-cln-08", "hl-lip-05", "hl-hnd-07"];
function renderStartScreen() {
  const visible = !state.wizardOpen && !state.routine;
  document.getElementById("start-screen").classList.toggle("hidden", !visible);
  if (!visible) return;
  const picked = START_SHELF_IDS.map((id) => state.catalog.find((p) => p.id === id)).filter(Boolean);
  const items = picked.length >= 5 ? picked : state.catalog.slice(0, 7);
  document.getElementById("start-shelf-items").innerHTML = renderShelfRow(
    items.map((p) => ({ ...p, name: slotLabel(p.category), note: formatMoneyFromUsd(p.price_usd) }))
  );
  const total = items.reduce((sum, p) => sum + p.price_usd, 0);
  document.getElementById("start-shelf-note").textContent =
    `Пример: базовый набор на ${formatMoneyFromUsd(total)} по ценам каталога.`;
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
    1: ["Что подбираем?", "Выберите одно или несколько направлений."],
    2: ["Расскажите о себе", "Чем точнее ответы, тем точнее подбор. Любой вопрос можно пропустить."],
    3: ["Что уже есть дома?", "Эти средства войдут в план, и тратить на них бюджет не придётся."],
    4: ["Сколько готовы потратить?", "Мы не выйдем за эту сумму."],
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
  document.getElementById("wizard-goto-chat-btn").classList.toggle("hidden", step !== 1);
  document.getElementById("wizard-skip-btn").classList.toggle("hidden", step !== 2 && step !== 3);
  document.getElementById("wizard-next-btn").textContent = step === 4 ? "Собрать план" : "Далее";

  if (step === 1) renderWizardStep1();
  if (step === 2) renderWizardStep2();
  if (step === 3) renderWizardStep3();
  if (step === 4) renderWizardStep4();
}

const DOMAIN_PACK = {
  skincare: "moisturizer", haircare: "shampoo", bodycare: "body_cleanser", hands_lips: "hand_cream",
  grooming: "shaving_prep", fragrance: "fragrance", makeup: "lip_makeup",
};

function renderWizardStep1() {
  const grid = document.getElementById("wiz-domains-grid");
  grid.innerHTML = "";
  for (const dom of state.metadata.domains) {
    const selected = state.draft.domains.includes(dom.id);
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = `domain-card tone-${dom.id} ${selected ? "selected" : ""}`;
    btn.setAttribute("aria-pressed", String(selected));
    btn.innerHTML = `${renderPack({ domain: dom.id, category: DOMAIN_PACK[dom.id], size_ml: dom.id === "bodycare" ? 400 : 200 })}<span class="domain-card-text"><strong>${escapeHtml(dom.label)}</strong><span>${escapeHtml(dom.hint)}</span></span>`;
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
  personalBox.className = "question-group";
  personalBox.innerHTML = "<h2>Привычки</h2>";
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

  if (d.domains.includes("skincare")) {
    const box = document.createElement("div");
    box.className = "question-group";
    box.innerHTML = "<h2>Лицо</h2>";
    box.appendChild(buildChipSection("Тип кожи лица", m.skin_types, (id) => d.skin_type === id, (id) => { d.skin_type = id; }));
    box.appendChild(buildChipSection("Задачи ухода за лицом", m.skincare_goals, (id) => d.skincare_goals.includes(id), (id) => toggleInArray(d.skincare_goals, id)));
    host.appendChild(box);
  }

  if (d.domains.includes("haircare")) {
    const box = document.createElement("div");
    box.className = "question-group";
    box.innerHTML = "<h2>Волосы и кожа головы</h2>";
    box.appendChild(buildChipSection("Текстура волос", m.hair_types, (id) => d.hair_type === id, (id) => { d.hair_type = id; }));
    box.appendChild(buildChipSection("Особенности кожи головы и волос", m.hair_traits, (id) => d.hair_traits.includes(id), (id) => toggleInArray(d.hair_traits, id)));
    box.appendChild(buildChipSection("Цели для волос", m.haircare_goals, (id) => d.haircare_goals.includes(id), (id) => toggleInArray(d.haircare_goals, id)));
    host.appendChild(box);
  }

  if (d.domains.includes("bodycare")) {
    const box = document.createElement("div");
    box.className = "question-group";
    box.innerHTML = "<h2>Тело</h2>";
    box.appendChild(buildChipSection("Кожа тела", m.body_skin_types, (id) => d.body_skin_type === id, (id) => { d.body_skin_type = id; }));
    box.appendChild(buildChipSection("Задачи ухода за телом", m.bodycare_goals, (id) => d.bodycare_goals.includes(id), (id) => toggleInArray(d.bodycare_goals, id)));
    host.appendChild(box);
  }

  if (d.domains.includes("hands_lips")) {
    const box = document.createElement("div");
    box.className = "question-group";
    box.innerHTML = "<h2>Руки, губы и ноги</h2>";
    box.appendChild(buildChipSection("Что подобрать", m.hands_lips_goals, (id) => d.hands_lips_goals.includes(id), (id) => toggleInArray(d.hands_lips_goals, id)));
    host.appendChild(box);
  }

  if (d.domains.includes("grooming")) {
    const box = document.createElement("div");
    box.className = "question-group";
    box.innerHTML = "<h2>Бритьё и борода</h2>";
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
    box.className = "question-group";
    box.innerHTML = "<h2>Парфюмерия и ароматы</h2>";
    box.appendChild(buildChipSection("Предпочитаемые направления аромата", m.fragrance_families, (id) => d.fragrance_families.includes(id), (id) => toggleInArray(d.fragrance_families, id)));
    box.appendChild(buildChipSection("Интенсивность", m.fragrance_intensities, (id) => d.fragrance_intensity === id, (id) => { d.fragrance_intensity = id; }));
    box.appendChild(buildChipSection("Ситуация использования", m.fragrance_occasions, (id) => d.fragrance_occasions.includes(id), (id) => toggleInArray(d.fragrance_occasions, id)));
    host.appendChild(box);
  }

  if (d.domains.includes("makeup")) {
    const box = document.createElement("div");
    box.className = "question-group";
    box.innerHTML = "<h2>Декоративная косметика</h2>";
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
  host.appendChild(personalBox);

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
    list.innerHTML = '<p class="muted">Пока пусто. Можно пропустить и добавить средства позже на полке.</p>';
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
  const presetsKzt = [10000, 15000, 25000, 40000];
  for (const usd of state.currency === "KZT" ? presetsKzt.map((v) => v / state.kztRate) : presetsUsd) {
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
    btn.textContent = "Собрать план";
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

function capitalize(text) {
  const value = String(text || "");
  return value.charAt(0).toUpperCase() + value.slice(1);
}
function renderFacts(facts, cls = "facts") {
  const rows = facts.filter(([, value]) => value);
  return `<dl class="${cls}">${rows.map(([k, v]) => `<div><dt>${k}</dt><dd>${escapeHtml(capitalize(v))}</dd></div>`).join("")}</dl>`;
}

function pluralRu(n, one, few, many) {
  const d = n % 10, h = n % 100;
  if (d === 1 && h !== 11) return one;
  return d >= 2 && d <= 4 && (h < 12 || h > 14) ? few : many;
}

const openItems = new Set();
function bindItemToggles(host) {
  host.querySelectorAll("[data-toggle-item]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const key = btn.dataset.toggleItem;
      const open = btn.getAttribute("aria-expanded") !== "true";
      btn.setAttribute("aria-expanded", String(open));
      btn.closest(".item").classList.toggle("open", open);
      if (open) openItems.add(key); else openItems.delete(key);
    });
  });
}

/* One product line: drawing, name, price, main action. Everything else opens below it. */
function renderItem({ key, item, title, sub, price, quick = "", body }) {
  const open = openItems.has(key);
  return `
    <article class="item ${open ? "open" : ""}">
      <div class="item-row">
        ${renderPackTile(item)}
        <button type="button" class="item-toggle" data-toggle-item="${escapeHtml(key)}" aria-expanded="${open}">
          <span class="item-title">${escapeHtml(title)}</span>
          <span class="item-sub">${escapeHtml(sub)}</span>
        </button>
        <span class="item-price">${price}</span>
        <div class="item-quick">${quick}</div>
      </div>
      <div class="item-body">${body}</div>
    </article>`;
}

function renderRoutineItem(s) {
  const owned = s.status === "owned";
  const typeNote = /тип (кожи|волос).*не указан/i;
  const reason = (s.match_reasons || []).find((text) => !typeNote.test(text));
  const limits = (s.data_limitations || []).filter((text) => !typeNote.test(text));
  const variant = renderVariantLine(s);
  const known = state.catalog.find((p) => p.id === s.product_id);
  const ingredients = s.ingredients_known ? (known?.key_ingredients_ru || s.key_ingredients || []).join(", ") : "";
  const facts = [
    ["Когда", s.usage_time],
    ["Почему", owned ? "Уже есть у вас" : (reason || "").replace(/^Для чего: /, "")],
    ["В составе", ingredients || (s.ingredients_known ? "" : "Не указан, совместимость не проверена")],
    ["Хватит", s.estimated_days_supply ? `Примерно на ${s.estimated_days_supply} дн.` : ""],
    ["Магазин", s.store_name],
  ];
  const ownBtn = owned ? "" : `<button type="button" class="btn-ghost btn-sm" data-action="mark-owned" data-pid="${escapeHtml(s.product_id)}">Уже есть</button>`;
  return renderItem({
    key: `step-${s.slot}`,
    item: s,
    title: s.name,
    sub: [s.slot_label, variant, s.is_pinned ? "закреплено" : ""].filter(Boolean).join(", "),
    price: owned ? '<span class="muted">Есть</span>' : formatMoneyFromUsd(s.effective_cost_usd),
    quick: ownBtn + (owned ? "" : renderStoreLinkHtml(s)),
    body: `
      ${renderPhoto(s)}
      ${renderFacts(facts)}
      ${limits.map((text) => `<p class="limitation-note">${escapeHtml(text)}</p>`).join("")}
      <div class="item-actions">
        <span class="only-mobile">${renderStoreLinkHtml(s, "btn-primary btn-sm")}${ownBtn}</span>
        <button type="button" class="btn-ghost btn-sm" data-action="replace" data-slot="${escapeHtml(s.slot)}" data-pid="${escapeHtml(s.product_id)}">Заменить</button>
        ${owned ? "" : `<button type="button" class="btn-ghost btn-sm" data-action="pin" data-slot="${escapeHtml(s.slot)}" data-pid="${escapeHtml(s.product_id)}" data-pinned="${s.is_pinned ? "1" : "0"}">${s.is_pinned ? "Открепить" : "Закрепить"}</button>`}
        <button type="button" class="btn-ghost btn-sm" data-action="dislike" data-slot="${escapeHtml(s.slot)}" data-pid="${escapeHtml(s.product_id)}" data-name="${escapeHtml(s.name)}">Не подошло</button>
      </div>`,
  });
}

function renderRoutineView() {
  renderWizard();
  renderStartScreen();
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

  // Headline: what it costs and what is left
  const buyCount = r.steps.filter((s) => s.status === "recommended").length;
  const ownedCount = r.steps.length - buyCount;
  document.getElementById("routine-summary-text").textContent = buyCount
    ? `${formatMoneyFromUsd(r.total_new_spend_usd)} за ${buyCount}\u00a0${pluralRu(buyCount, "средство", "средства", "средств")}`
    : "Докупать ничего не нужно";
  document.getElementById("plan-remaining").textContent = [
    `Бюджет ${formatMoneyFromUsd(r.budget_usd)}, останется ${formatMoneyFromUsd(r.remaining_budget_usd)}.`,
    ownedCount ? `Ещё ${ownedCount}\u00a0${pluralRu(ownedCount, "средство", "средства", "средств")} уже есть у вас.` : "",
  ].filter(Boolean).join(" ");
  const spentShare = r.budget_usd > 0 ? Math.min(100, (r.total_new_spend_usd / r.budget_usd) * 100) : 0;
  document.getElementById("budget-meter-fill").style.width = `${spentShare}%`;

  // Budget rebalance input
  const rebInput = document.getElementById("live-budget-input");
  rebInput.step = "any";
  rebInput.value = usdToDisplayNumber(r.budget_usd, state.currency);
  readBudget(rebInput.id, false);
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
            <span class="diff-delta">${escapeHtml(d.display_delta || "")}</span>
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

  const stepBySlot = new Map(r.steps.map((s) => [s.slot, s]));
  schedHost.innerHTML = blocks
    .map(([heading, items]) => `
      <ol class="shelf-row" aria-label="${escapeHtml(heading)}">
        ${renderShelfRow(items.map((it) => {
          const step = stepBySlot.get(it.slot) || {};
          return { slot: it.slot, domain: step.domain, size_ml: step.size_ml, name: it.product_name, note: it.usage_note };
        }))}
      </ol>`)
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
    button.type = "button";
    button.className = "pill";
    button.textContent = name;
    button.onclick = () => selectTime(i);
    tabs.append(button);
  });
  selectTime(Math.max(0, blocks.findIndex(([name]) => name === state.scheduleTime)));
  schedHost.closest(".plan-section").hidden = blocks.length === 0;

  // Shopping list grouped by area
  const grid = document.getElementById("routine-cards-grid");
  const filteredSteps = r.steps.filter((s) =>
    state.routineFilter === "all" ? true : s.status === state.routineFilter
  );
  const groups = [...new Set(filteredSteps.map((s) => s.domain))];
  grid.innerHTML = groups.length
    ? groups.map((domain) => {
        const steps = filteredSteps.filter((s) => s.domain === domain);
        const cost = steps.reduce((sum, s) => sum + s.effective_cost_usd, 0);
        return `
          <div class="item-group">
            <div class="item-group-head"><h3>${escapeHtml(domainLabel(domain))}</h3><span>${formatMoneyFromUsd(cost)}</span></div>
            ${steps.map(renderRoutineItem).join("")}
          </div>`;
      }).join("")
    : '<p class="muted">В этом фильтре средств нет.</p>';
  bindItemToggles(grid);
  grid.querySelectorAll("[data-action]").forEach((btn) => {
    btn.addEventListener("click", () => handleCardAction(btn));
  });

  // Compatibility & Notices
  const compatCard = document.getElementById("compatibility-card");
  const compatContent = document.getElementById("compatibility-content");
  const itemsHtml = [];

  const unknown = [["skincare", "skin_type", "кожи"], ["haircare", "hair_type", "волос"]]
    .filter(([domain, key]) => state.profile?.domains?.includes(domain) && (!state.profile[key] || state.profile[key] === "unknown"))
    .map(([, , label]) => label);
  if (unknown.length) {
    itemsHtml.push(`<p class="plan-note">Тип ${unknown.join(" и ")} не указан, поэтому подбор универсальный. <button type="button" class="btn-link" data-specify>Указать</button></p>`);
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
    itemsHtml.push(`<p class="${resolved ? "plan-note" : "alert alert-warning"}">${escapeHtml(w)}</p>`);
  }
  const notices = document.getElementById("plan-notices");
  notices.innerHTML = itemsHtml.join("");
  notices.querySelectorAll("[data-specify]").forEach(btn => btn.onclick = () => openWizard(2));
  notices.querySelectorAll("[data-fix]").forEach(btn => btn.onclick = () => openReplaceModal(btn.dataset.fix, btn.dataset.pid));
  itemsHtml.length = 0;
  for (const syn of r.synergies || []) {
    itemsHtml.push(`
      <p class="pairing"><strong>${escapeHtml(syn.title)}.</strong> ${escapeHtml(syn.explanation)}</p>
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
          ${renderPackTile({ ...a, slot, domain: state.metadata.slots[slot]?.domain })}
          <div class="alt-main">
            <strong>${escapeHtml(a.name)}</strong>
            <span class="muted">${escapeHtml([renderVariantLine(a), ...(a.differences || []).map((d) => d.charAt(0).toLowerCase() + d.slice(1))].filter(Boolean).join(", "))}</span>
            ${(a.data_limitations || []).filter((text) => !/не указан/i.test(text)).slice(0, 1).map((text) => `<span class="muted">${escapeHtml(text)}</span>`).join("")}
            <span>${renderStoreLinkHtml(a, "btn-link").replace("Купить", "Смотреть в магазине").replace("Найти", "Найти в магазине")}</span>
          </div>
          <span class="item-price">${escapeHtml(a.display_price)}</span>
          <div class="item-quick">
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
      return `Открыто: ${item.opened_date}, хранить до ${until} (${item.pao_months} мес.)`;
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
      <div class="empty">
        <p class="lead">Здесь пока пусто. Добавьте средства, которыми пользуетесь, и план станет дешевле.</p>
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
          ? `Примерно на ${it.estimated_days_supply} дн.`
          : "";
      const facts = [
        ["Цена", it.price_usd != null ? formatMoneyFromUsd(it.price_usd) : ""],
        ["Срок", paoStr || supplyStr],
        ["Магазин", it.store_name],
        ["Состав", it.ingredients_known ? "" : "Не указан, совместимость не проверена"],
        ["Заметка", it.notes],
      ];
      const paused = it.status === "using" && !it.in_active_routine;
      return renderItem({
        key: `shelf-${it.id}`,
        item: it,
        title: it.name,
        sub: [slotLabel(it.category), renderVariantLine(it)].filter(Boolean).join(", "),
        price: `<span class="muted">${escapeHtml(paused ? "Не в плане" : STATUS_LABELS_RU[it.status] || it.status)}</span>`,
        quick: `<button type="button" class="btn-ghost btn-sm" data-shelf-edit="${it.id}">Изменить</button>`,
        body: `
          ${renderPhoto(it)}
          ${renderFacts(facts)}
          <div class="item-actions">
            ${it.status !== "using"
              ? `<button type="button" class="btn-secondary btn-sm" data-shelf-status="using" data-id="${it.id}">Снова использую</button>`
              : `<button type="button" class="btn-secondary btn-sm" data-shelf-toggle-active="${it.in_active_routine ? "0" : "1"}" data-id="${it.id}">${it.in_active_routine ? "Убрать из плана" : "Вернуть в план"}</button>`}
            ${it.status !== "finished" ? `<button type="button" class="btn-ghost btn-sm" data-shelf-status="finished" data-id="${it.id}">Закончилось</button>` : ""}
            ${it.status !== "disliked" ? `<button type="button" class="btn-ghost btn-sm" data-shelf-status="disliked" data-id="${it.id}">Не подошло</button>` : ""}
            <span class="only-mobile"><button type="button" class="btn-ghost btn-sm" data-shelf-edit="${it.id}">Изменить</button></span>
            ${renderStoreLinkHtml(it, "btn-ghost btn-sm")}
            <button type="button" class="btn-ghost btn-sm danger-text" data-shelf-delete="${it.id}">Удалить</button>
          </div>`,
      });
    })
    .join("");

  bindItemToggles(host);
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
      '<p class="muted">Ничего не нашлось. Измените фильтры или нажмите «Добавить своё».</p>';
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
          <div class="catalog-art tone-${escapeHtml(p.domain)}">${renderPack(p)}${renderPhoto(p)}</div>
          <div class="catalog-card-title">${escapeHtml(p.name)}</div>
          <div class="muted">${escapeHtml([p.category_label, variant].filter(Boolean).join(", "))}</div>
          <div class="catalog-card-actions">
            <span class="item-price">${escapeHtml(p.display_price || formatMoneyFromUsd(p.price_usd))}</span>
            ${renderStoreLinkHtml(p, "btn-ghost btn-sm").replace("Купить", "Смотреть").replace("Найти", "Смотреть")}
            ${onShelf
              ? '<span class="muted">На полке</span>'
              : `<button type="button" class="btn-secondary btn-sm" data-quick-add="${escapeHtml(p.id)}">На полку</button>`}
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
          <div class="inline-actions">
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
    banner.textContent = "План изменится только после вашего подтверждения.";
  } else if (state.llmConfigured) {
    banner.textContent = "План изменится только после вашего подтверждения.";
  } else {
    banner.textContent = "ИИ-модель не подключена, отвечает помощник по каталогу.";
  }

  document.getElementById("chat-clear-btn").classList.toggle("hidden", !state.chat.length);
  const box = document.getElementById("chat-messages");
  if (!state.chat.length && !state.chatSending) {
    box.innerHTML = `
      <div class="chat-empty">
        <p class="lead">Опишите кожу, волосы и бюджет. Например: «Сухая кожа, нужен крем, шампунь и гель для душа на 15 000 ₸».</p>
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
          </div>
        `;
      }
      const sourceLabel =
        m.ai_source === "llm_unavailable" ? "Модель недоступна, ответ рассчитан по каталогу" : "";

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
                ${product ? renderStoreLinkHtml(product, "btn-link") : ""}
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
            : `<div class="muted">${pStatus === "applied" ? "Изменения применены" : "Предложение отклонено"}</div>`;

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
            <div class="chat-bubble assistant">
            ${sourceLabel ? `<span class="chat-source-tag">${escapeHtml(sourceLabel)}</span>` : ""}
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
        <div class="chat-bubble assistant typing">
          <span id="chat-preview"></span>
          <div class="chat-progress">Готовлю ответ, <span id="chat-clock">0</span> с
          <button type="button" class="btn-link" id="chat-stop">Остановить</button></div>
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
      <div class="section-head">
        <div>
          <h2>Аккаунт</h2>
          <p class="muted">Сейчас план привязан к этому браузеру.</p>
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
    <div class="section-head">
      <div>
        <h2>Аккаунт</h2>
        <p class="muted">${escapeHtml(acc.login)}</p>
      </div>
      <button type="button" id="profile-logout-btn" class="btn-secondary btn-sm">Выйти</button>
    </div>
    <div class="field-block">
      <span class="field-label">Вариант профиля</span>
      <div class="chip-grid">${modeChips}</div>
    </div>
    <details>
      <summary>Сменить пароль</summary>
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
    state.wizardOpen = false;
    renderAll();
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
    host.innerHTML = '<p class="muted">Анкета ещё не заполнена.</p>';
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
    ${renderFacts([

        ["Категории", domLabels || "Не выбраны"],
        ["Бюджет", formatMoneyFromUsd(p.budget_usd)],
        ["Сложность", compLabel],
        ["Тип кожи", lookupMetaLabel("skin_types", p.skin_type, "Не указан")],
        ["Волосы", lookupMetaLabel("hair_types", p.hair_type, "Не указано")],
        ["Пол", genderLabel],
        ["Бритьё", shavingLabel],
        ["Борода", beardLabel],
        ["Макияж", makeupLabel],
        ["Ограничения", avLabels || "Нет"],
        ["Пожелания", p.concerns_text],
      ], "facts facts-wide")}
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

  document.getElementById("start-wizard-btn").addEventListener("click", () => openWizard(1));
  document.getElementById("start-chat-btn").addEventListener("click", () => {
    switchView("chat");
    document.getElementById("chat-input").focus();
  });
  document.getElementById("brand-home").addEventListener("click", () => {
    state.wizardOpen = false;
    switchView("routine");
    renderAll();
    window.scrollTo(0, 0);
  });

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
      window.scrollTo(0, 0);
    }
  });

  document.getElementById("wizard-skip-btn").addEventListener("click", () => {
    if (state.wizardStep < 4) {
      state.wizardStep += 1;
      renderWizard();
      window.scrollTo(0, 0);
    }
  });

  document.getElementById("wizard-next-btn").addEventListener("click", () => {
    if (state.wizardStep === 2) {
      state.draft.concerns_text = document.getElementById("wiz-concerns")?.value.trim() || "";
    }
    if (state.wizardStep < 4) {
      state.wizardStep += 1;
      renderWizard();
      window.scrollTo(0, 0);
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
    state.wizardOpen = false;
    await reloadWorkspace();
    switchView("routine");
    showToast("Данные сброшены");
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
    const modal = [...dialogs.keys()].at(-1);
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

init();
