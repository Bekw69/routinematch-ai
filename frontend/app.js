/* MySelfCare — Russian UI, Guided 4-Step Wizard, Persistent Shelf, Single-Slot Replace & Assistant */

const WORKSPACE_STORAGE_KEY = "routinematch_workspace_id";
const AUTH_TOKEN_STORAGE_KEY = "routinematch_auth_token";
const GUEST_MODE_STORAGE_KEY = "routinematch_guest_mode";
const LOGGED_OUT_KEY = "myselfcare_logged_out";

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
    "X-Language": prefs.lang,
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
    throw new Error(t("Сессия завершена. Войдите повторно."));
  }
  if (!res.ok) {
    let text = t("Ошибка сервера ({status})", { status: res.status }), detail = "";
    try {
      const err = await res.json();
      detail = err.detail;
      if (typeof err.detail === "string") text = tr(err.detail);
      else if (Array.isArray(err.detail)) {
        const fields = {login: t("логин"), password: t("пароль"), message: t("сообщение"),
          budget_usd: t("бюджет"), new_budget_usd: t("бюджет"), display_name: t("имя")};
        text = err.detail.map(issue => {
          const label = fields[issue?.loc?.at(-1)] || t("введённые данные");
          const min = issue?.ctx?.min_length, max = issue?.ctx?.max_length;
          if (min) return t("Проверьте {label}. Минимум символов — {min}.", { label, min });
          if (max) return t("Проверьте {label}. Максимум символов — {max}.", { label, max });
          return t("Проверьте {label}.", { label });
        }).join(" ");
      }
    } catch (_) {}
    throw Object.assign(new Error(text), { source: typeof detail === "string" ? detail : text });
  }
  return path === "/api/chat/stream" ? res : res.json();
}

const state = {
  avatarDraft: undefined, // a new photo in the open profile editor: a picture, null to remove it, undefined for no change
  metadata: null,
  catalog: [],
  currency: "KZT",
  kztRate: 500,
  fxDisclosure: "",
  llmConfigured: false,
  llmProvider: "none",
  llmModel: null,

  activeView: "home",
  chatOpen: false,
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
    limit: 24,
    totalCount: 0,
    hasMore: false,
    items: [],
    brands: [],
    loading: false,
  },

  // Draft profile during wizard
  draft: null,
};

const starterDomains = (gender) => ["skincare", "haircare", "bodycare", "hands_lips", ...(gender === "male" ? ["grooming"] : [])];
function defaultDraft() {
  const gp = state.account?.gender_profile || "individual";
  const mappedGender = gp === "male" ? "male" : gp === "female" ? "female" : "unspecified";
  return {
    display_name: state.displayName || state.account?.display_name || "",
    gender: mappedGender,
    domains: starterDomains(mappedGender),
    routine_complexity: "standard",
    price_tier: "balanced",
    currency: state.currency,
    skin_type: "unknown",
    skincare_goals: [],
    hair_type: "unknown",
    hair_traits: [],
    haircare_goals: [],
    body_skin_type: "unknown",
    bodycare_goals: [],
    hands_lips_goals: [],
    oral_goals: [],
    nails_goals: [],
    stores: [],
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
  note.textContent = invalid && validate ? t("Введите сумму от 0 до {max}", { max: formatMoneyFromUsd(2000) }) : "";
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

function pressPill(btn, active) {
  btn.classList.toggle("active", active);
  btn.setAttribute("aria-pressed", String(active));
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
  using: msg("Уже есть"),
  wishlist: msg("Хочу купить"),
  finished: msg("Закончилось"),
  disliked: msg("Не подошло"),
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
  toothpaste: '<path class="b" d="M22 22h56l-8 104H30z"/><rect class="k" x="21" y="14" width="58" height="9" rx="2"/><path class="k" d="M34 126h32v20a4 4 0 0 1-4 4H38a4 4 0 0 1-4-4z"/><path class="l" d="M33 44h34l-3 46H36z"/>',
  toothbrush: '<rect class="b" x="45" y="44" width="10" height="106" rx="5"/><rect class="b" x="43" y="10" width="11" height="40" rx="5"/><path class="k" d="M54 13h11v30H54z"/><path class="l" d="M47 96h6v34h-6z"/>',
  floss: '<path class="line" d="M62 100c12-6 18 2 24-4"/><rect class="b" x="22" y="92" width="50" height="58" rx="12"/><circle class="l" cx="47" cy="124" r="15"/><circle class="k" cx="47" cy="124" r="5"/>',
  razor: '<path class="k" d="M22 14h56a4 4 0 0 1 4 4v14a4 4 0 0 1-4 4H22a4 4 0 0 1-4-4V18a4 4 0 0 1 4-4z"/><path class="l" d="M25 20h50v3H25zM25 27h50v3H25z"/><path class="b" d="M42 36h16l-2 18c4 30 3 66 0 90a6 6 0 0 1-12 0c-3-24-4-60 0-90z"/><path class="l" d="M47 70h6v44h-6z"/>',
  polish: '<path class="k" d="M41 44a5 5 0 0 1 5-5h8a5 5 0 0 1 5 5l3 52H38z"/><path class="b" d="M32 96h36a8 8 0 0 1 8 8v36a10 10 0 0 1-10 10H34a10 10 0 0 1-10-10v-36a8 8 0 0 1 8-8z"/><rect class="l" x="36" y="112" width="28" height="18" rx="3"/>',
  sponge: '<path class="line" d="M50 80C36 60 40 34 50 34s14 26 0 46"/><path class="b" d="M50 76c8 0 11 6 17 8s13 3 15 10-1 11 0 17-1 14-8 17-9 8-15 12-12 2-18 2-13-1-17-7-11-6-13-13 2-11 2-17 0-14 7-17 10-4 15-8 9-4 15-4z"/><circle class="l" cx="40" cy="104" r="5"/><circle class="l" cx="60" cy="112" r="6"/><circle class="l" cx="46" cy="126" r="4"/>',
};
const PACK_BY_CATEGORY = {
  makeup_remover: "cylinder", cleanser: "tube", toner_exfoliant: "cylinder", serum_treatment: "dropper", moisturizer: "jar", sunscreen: "sunscreen",
  shampoo: "bottle", conditioner: "tottle", hair_treatment: "jar", heat_protectant: "spray", hair_styling: "can",
  body_cleanser: "pump", bath_tools: "sponge", body_moisturizer: "pump", deodorant: "rollon", body_treatment: "jar",
  lip_balm: "stick", hand_cream: "tube", foot_care: "tube",
  razor: "razor", hair_removal: "tube", shaving_prep: "can", aftershave: "perfume", beard_care: "dropper",
  fragrance: "perfume", base_makeup: "foundation", brow_lash: "mascara", lip_makeup: "lipstick",
  toothpaste: "toothpaste", toothbrush: "toothbrush", dental_floss: "floss", mouthwash: "cylinder",
  nail_care: "dropper", nail_polish: "polish", nail_polish_remover: "bottle",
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
  if (category === "nail_care" && /укрепитель/.test(name)) return "polish";
  if (category === "moisturizer" && /soft|lotion|лосьон/.test(name) === false && /intensive moisture|atoderm/.test(name)) return "tube";
  if (category === "cleanser" && size >= 230) return "pump";
  if (category === "moisturizer" && /lotion|лосьон/.test(name)) return "pump";
  if (category === "body_cleanser" && size > 0 && size < 300) return "tottle";
  if (category === "body_moisturizer" && size > 0 && size < 150) return "tube";
  if (category === "sunscreen" && /крем|cream/.test(name)) return "tube";
  if (category === "aftershave" && /крем|гель/.test(name)) return "tube";
  return PACK_BY_CATEGORY[category] || "bottle";
}
// The same outline again with a soft light-to-dark gradient, so a drawing looks round.
function shadePack(shape) {
  return (shape.match(/<[^>]+class="[bk]"[^>]*\/>/g) || []).join("").replace(/class="[bk]"/g, 'class="s"');
}
const PRODUCT_PHOTO_VERSION = "20261221c";
function renderPack(item, eager = false) {
  const product = item.product_id
    ? state.catalog.find(p => p.id === item.product_id) || item
    : item;
  if (product.image_url) {
    const label = product.image_is_example ? t("Пример формы") : "";
    const loadingAttr = eager ? 'loading="eager" decoding="sync"' : 'loading="lazy" decoding="async"';
    const sep = product.image_url.includes("?") ? "&" : "?";
    const imgSrc = `${product.image_url}${sep}v=${PRODUCT_PHOTO_VERSION}`;
    return `<span class="product-shot">
      <img src="${escapeHtml(imgSrc)}" alt="${escapeHtml(label || product.name)}" ${loadingAttr}>
      ${label ? `<small>${t("Пример формы")}</small>` : ""}
    </span>`;
  }
  // Domain choices and manually entered items have no catalog photo.
  const shape = PACK_SHAPES[packShape(item)];
  return `<svg class="pack tone-${escapeHtml(item.domain || "skincare")}" style="--scale:${packScale(item).toFixed(2)}" viewBox="0 0 100 150" aria-hidden="true">${shape}${shadePack(shape)}</svg>`;
}
function renderPackTile(item, cls = "") {
  return `<span class="pack-tile tone-${escapeHtml(item.domain || "skincare")} ${cls}">${renderPack(item)}</span>`;
}

function getUserInitials(name) {
  const cleaned = (name || "").trim();
  if (!cleaned) return t("Я");
  const parts = cleaned.split(/\s+/).filter(Boolean);
  if (parts.length >= 2) {
    return (parts[0][0] + parts[1][0]).toUpperCase();
  }
  return cleaned.slice(0, 2).toUpperCase();
}

function renderAvatarInner(avatarUrl, name) {
  if (avatarUrl) {
    return `<img src="${escapeHtml(avatarUrl)}" alt="${escapeHtml(name || t("Аватар"))}" />`;
  }
  return escapeHtml(getUserInitials(name));
}


function renderVariantLine(item) {
  if (item.variant_label) return item.variant_label.split(" · ").map(tr).join(", ");
  if (item.size_ml) return t("{sizeMl} мл", { sizeMl: item.size_ml });
  return "";
}

function renderStoreLinkHtml(item, cls = "btn-secondary btn-sm") {
  if (!item.product_url) return "";
  const store = item.store_name || t("магазине");
  const direct = item.link_type === "direct_product";
  const title = direct ? t("Страница товара в {store}, откроется в новой вкладке", { store }) : t("Поиск в {store}, откроется в новой вкладке", { store });
  return `<a href="${escapeHtml(item.product_url)}" target="_blank" rel="noopener noreferrer" class="${cls}" title="${escapeHtml(title)}">${direct ? t("Купить") : t("Найти")}</a>`;
}

const DEMO_PRESETS = {
  daily_use: {
    profile: {
      domains: ["skincare", "oral", "haircare", "bodycare"],
      routine_complexity: "standard",
      skin_type: "dry",
      skincare_goals: ["hydration"],
      avoidances: [],
      concerns_text: "",
      budget_usd: 60,
    },
    shelf: [],
    memories: [{ kind: "allergy", text: msg("ланолин") }, { kind: "like", text: msg("лёгкие текстуры") }],
    // product, days ago, price paid in dollars
    bought: [["hr-shp-11", 75, 4.1], ["sk-moi-03", 52, 19], ["or-brs-01", 48, 0.7], ["or-pst-02", 48, 2.6], ["sk-cln-09", 34, 17], ["sk-spf-02", 8, 16]],
    city: "almaty",
    diary: [[21, ["dry"], msg("Стянутость после умывания")], [9, ["dry", "redness"], msg("Покраснели щёки после прогулки")], [1, ["calm"], msg("Стало спокойнее")]],
    marks: [[6, "am"], [6, "pm"], [5, "am"], [5, "pm"], [4, "am"], [3, "am"], [3, "pm"], [2, "am"], [2, "pm"], [1, "am"], [1, "pm"]],
  },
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
      concerns_text: msg("Высыпания, жирный блеск и шелушение кожи головы"),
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
      concerns_text: msg("Сухость кожи, уже пользуюсь ретинолом"),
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
      concerns_text: msg("Раздражение после бритья, пользуюсь феном"),
      budget_usd: 75,
    },
    shelf: [],
  },
};

/* ==================== INITIALIZATION ==================== */
async function init() {
  await startLanguage();
  bindPreferences();
  try {
    const sharedToken = window.location.pathname.match(/^\/u\/([\w-]+)\/?$/)?.[1];
    const [meta, ws] = await Promise.all([api("/api/metadata"), sharedToken ? null : api("/api/workspace")]);
    state.metadataSource = meta;
    state.metadata = localizeMetadata(meta);
    state.kztRate = meta.currency?.demo_kzt_per_usd || 500;
    if (sharedToken) return showSharedProfile(sharedToken);
    state.fxDisclosure = state.metadata.currency?.disclosure || "";
    applyWorkspaceState(ws);

    const cat = await api(`/api/catalog?currency=${state.currency}`);
    state.catalog = cat.products || [];

    document.getElementById("fx-note").textContent = catalogPriceNote();
    populateCategorySelects();
    populateSearchFilterSelects();
    bindEvents();
    bindSearchEvents();
    bindJiraEvents();
    bindNavigation();
    bindTodayEvents();
    bindToolEvents();

    state.wizardOpen = false;
    startNavigation(renderAll());
    loadWeather();
    greetAfterLogout();

  } catch (err) {
    showToast(t("Не удалось загрузить данные: {message}", { message: err.message }));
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
  state.bio = ws.bio || "";
  state.city = ws.city || null;
  state.share = ws.share || null;
  state.memories = ws.memories || [];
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
  document.querySelectorAll("[data-price-note]").forEach((el) => { el.textContent = catalogPriceNote(); });
  updateCurrencyUI();
  renderIdentityUI();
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

/* The answer of the assistant. What a language model wrote stays in the language it was written in. */
function chatText(m) {
  const text = readText(m.content) ?? m.content.split("\n\n").map((part) => readText(part) ?? part).join("\n\n");
  return escapeHtml(text).replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>");
}

// "Шампунь: L'Oréal…" and "Аллергия: ланолин": the label is ours, the rest is a name or the user's words.
function proposalName(a) {
  const name = a.product_name || a.old_product_name || "";
  const cut = name.indexOf(": ");
  const label = cut > 0 ? readText(name.slice(0, cut)) : null;
  return label ? label + name.slice(cut) : name;
}

function renderAll() {
  renderStartScreen();
  renderRoutineView();
  renderShelfView();
  renderChatView();
  renderProfileView();
  refreshSearchIfActive();
  return Promise.all([loadToday(), loadDiary()]);
}

/* Catalog prices are an estimate. The note says so wherever prices are compared. */
const rateNote = () => t("Пересчёт валюты условный: 1 $ = {kztRate} ₸.", { kztRate: state.kztRate });
const catalogPriceNote = () => `${t("Цены — ориентир каталога, а не сегодняшняя цена магазина.")} ${rateNote()}`;
function ownPriceLabel(it) {
  const listed = state.catalog.find((p) => p.id === it.product_id)?.price_usd;
  return `${formatMoneyFromUsd(it.price_usd)}, ${listed != null && Math.abs(listed - it.price_usd) < 0.005 ? t("ориентир каталога") : t("ваша цена")}`;
}

/* ==================== START SCREEN (PERMANENT LANDING) ==================== */
const START_SHELF_IDS = ["sk-cln-12", "sk-moi-11", "sk-spf-09", "or-brs-01", "or-pst-02", "fr-prf-06", "hr-shp-11", "hr-cnd-12", "bd-cln-08", "hl-lip-05", "hl-hnd-07", "nl-car-02"];
function renderStartScreen() {
  const items = START_SHELF_IDS.map((id) => state.catalog.find((p) => p.id === id)).filter(Boolean);
  document.getElementById("start-shelf-items").innerHTML = renderCabinet(
    groupByZone(items.map((p) => ({ ...p, tag: tagLabel(p.category), tagNote: formatMoneyFromUsd(p.price_usd) })))
  );
  const total = items.reduce((sum, p) => sum + p.price_usd, 0);
  document.getElementById("start-shelf-note").textContent = t("Пример полки, примерно на {total}", { total: formatMoneyFromUsd(total) });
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
    1: [t("Что подбираем?"), ""],
    2: [t("Расскажите о себе"), t("Любой вопрос можно пропустить.")],
    3: [t("Что уже есть дома?"), t("Эти средства войдут в план бесплатно.")],
    4: [t("Сколько готовы потратить?"), t("Мы не выйдем за эту сумму.")],
  };

  document.getElementById("wizard-step-label").textContent = t("Шаг {step} из 4", { step });
  document.getElementById("wizard-title").textContent = titles[step][0];
  document.getElementById("wizard-subtitle").textContent = titles[step][1];
  document.getElementById("wizard-subtitle").classList.toggle("hidden", !titles[step][1]);
  document.getElementById("wizard-progress-bar").style.width = `${step * 25}%`;
  document.getElementById("wizard-cancel-btn").classList.toggle("hidden", !state.routine);

  for (let i = 1; i <= 4; i++) {
    document.getElementById(`wizard-step-${i}`).classList.toggle("hidden", i !== step);
  }

  document.getElementById("wizard-back-btn").classList.toggle("hidden", step === 1);
  document.getElementById("wizard-next-btn").textContent = step === 4 ? t("Собрать план") : t("Далее");

  if (step === 1) renderWizardStep1();
  if (step === 2) renderWizardStep2();
  if (step === 3) renderWizardStep3();
  if (step === 4) renderWizardStep4();
}

const DOMAIN_PACK = {
  skincare: "moisturizer", haircare: "shampoo", bodycare: "body_cleanser", hands_lips: "hand_cream",
  grooming: "shaving_prep", fragrance: "fragrance", makeup: "lip_makeup", oral: "toothpaste", nails: "nail_polish",
};

function renderWizardStep1() {
  const d = state.draft;
  renderAudience(document.getElementById("wiz-audience"), audienceOf(d.gender), (gender) => {
    // Until the user picks zones, start with the ones people usually choose.
    const untouched = !state.profile && d.domains.join() === starterDomains(d.gender).join();
    d.gender = gender;
    if (untouched) d.domains = starterDomains(gender);
    renderWizardStep1();
  });
  const grid = document.getElementById("wiz-domains-grid");
  grid.innerHTML = "";
  for (const dom of state.metadata.domains) {
    const selected = state.draft.domains.includes(dom.id);
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = `domain-card tone-${dom.id} ${selected ? "selected" : ""}`;
    btn.setAttribute("aria-pressed", String(selected));
    btn.innerHTML = `${renderPack({ domain: dom.id, category: DOMAIN_PACK[dom.id], size_ml: dom.id === "bodycare" ? 400 : 200 })}<span class="domain-card-text"><strong>${escapeHtml(dom.label)}</strong></span>`;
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
  personalBox.innerHTML = `<h2>${t("Привычки")}</h2>`;
  const women = d.gender === "female";
  personalBox.appendChild(
    buildChipSection(
      t("Бритьё"),
      women ? [{ id: "unknown", label: t("Пропустить") }, { id: "none", label: t("Не бреюсь") }, { id: "body", label: t("Бреюсь") }] : m.shaving_habits,
      (id) => (d.shaving_habit || "unknown") === id,
      (id) => {
        d.shaving_habit = id;
        if (["face", "body", "both"].includes(id) && !d.domains.includes("grooming")) {
          d.domains.push("grooming");
        }
      }
    )
  );
  if (!women) personalBox.appendChild(
    buildChipSection(
      t("Борода и щетина"),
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
  if (d.gender !== "male" || d.domains.includes("makeup")) personalBox.appendChild(
    buildChipSection(
      t("Использование макияжа"),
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
    mkNote.textContent = t("Если выбрано лицо, в вечерний уход добавится шаг снятия макияжа.");
    personalBox.appendChild(mkNote);
  }

  if (d.domains.includes("skincare")) {
    const box = document.createElement("div");
    box.className = "question-group";
    box.innerHTML = `<h2>${t("Лицо")}</h2>`;
    box.appendChild(buildChipSection(t("Тип кожи лица"), m.skin_types, (id) => d.skin_type === id, (id) => { d.skin_type = id; }));
    box.appendChild(buildChipSection(t("Задачи ухода за лицом"), m.skincare_goals, (id) => d.skincare_goals.includes(id), (id) => toggleInArray(d.skincare_goals, id)));
    // Optional: the phototype from a selfie and one answer. It sets how strong the SPF is.
    const photo = document.createElement("div");
    photo.className = "field-block phototype-block";
    photo.innerHTML = `<span class="field-label">${t("Тон кожи и фототип")}</span>
      <p class="helper-note">${escapeHtml(d.phototype ? phototypeText(d) : t("По селфи и одному вопросу. Фото не покидает это устройство."))}</p>
      <button type="button" class="btn-secondary btn-sm">${d.phototype ? t("Изменить") : t("Определить по селфи")}</button>`;
    photo.querySelector("button").addEventListener("click", () => openSelfie((result) => {
      Object.assign(d, result);
      renderWizardStep2();
    }));
    box.appendChild(photo);
    host.appendChild(box);
  }

  if (d.domains.includes("haircare")) {
    const box = document.createElement("div");
    box.className = "question-group";
    box.innerHTML = `<h2>${t("Волосы и кожа головы")}</h2>`;
    box.appendChild(buildChipSection(t("Текстура волос"), m.hair_types, (id) => d.hair_type === id, (id) => { d.hair_type = id; }));
    box.appendChild(buildChipSection(t("Особенности кожи головы и волос"), m.hair_traits, (id) => d.hair_traits.includes(id), (id) => toggleInArray(d.hair_traits, id)));
    box.appendChild(buildChipSection(t("Цели для волос"), m.haircare_goals, (id) => d.haircare_goals.includes(id), (id) => toggleInArray(d.haircare_goals, id)));
    host.appendChild(box);
  }

  if (d.domains.includes("bodycare")) {
    const box = document.createElement("div");
    box.className = "question-group";
    box.innerHTML = `<h2>${t("Тело")}</h2>`;
    box.appendChild(buildChipSection(t("Кожа тела"), m.body_skin_types, (id) => d.body_skin_type === id, (id) => { d.body_skin_type = id; }));
    box.appendChild(buildChipSection(t("Задачи ухода за телом"), m.bodycare_goals, (id) => d.bodycare_goals.includes(id), (id) => toggleInArray(d.bodycare_goals, id)));
    host.appendChild(box);
  }

  if (d.domains.includes("hands_lips")) {
    const box = document.createElement("div");
    box.className = "question-group";
    box.innerHTML = `<h2>${t("Руки, губы и ноги")}</h2>`;
    box.appendChild(buildChipSection(t("Что подобрать"), m.hands_lips_goals, (id) => d.hands_lips_goals.includes(id), (id) => toggleInArray(d.hands_lips_goals, id)));
    host.appendChild(box);
  }

  for (const [domain, goals] of [["oral", "oral_goals"], ["nails", "nails_goals"]]) {
    if (!d.domains.includes(domain)) continue;
    const box = document.createElement("div");
    box.className = "question-group";
    box.innerHTML = `<h2>${domainLabel(domain)}</h2>`;
    box.appendChild(buildChipSection(t("Что важно"), m[goals], (id) => d[goals].includes(id), (id) => toggleInArray(d[goals], id)));
    host.appendChild(box);
  }

  if (d.domains.includes("grooming")) {
    const box = document.createElement("div");
    box.className = "question-group";
    box.innerHTML = `<h2>${women ? t("Бритьё и депиляция") : t("Бритьё и борода")}</h2>`;
    box.appendChild(
      buildChipSection(
        t("Что важно"),
        m.grooming_goals.filter((goal) => !women || !goal.id.startsWith("beard")),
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
    box.innerHTML = `<h2>${t("Парфюмерия и ароматы")}</h2>`;
    box.appendChild(buildChipSection(t("Предпочитаемые направления аромата"), m.fragrance_families, (id) => d.fragrance_families.includes(id), (id) => toggleInArray(d.fragrance_families, id)));
    box.appendChild(buildChipSection(t("Интенсивность"), m.fragrance_intensities, (id) => d.fragrance_intensity === id, (id) => { d.fragrance_intensity = id; }));
    box.appendChild(buildChipSection(t("Ситуация использования"), m.fragrance_occasions, (id) => d.fragrance_occasions.includes(id), (id) => toggleInArray(d.fragrance_occasions, id)));
    host.appendChild(box);
  }

  if (d.domains.includes("makeup")) {
    const box = document.createElement("div");
    box.className = "question-group";
    box.innerHTML = `<h2>${t("Декоративная косметика")}</h2>`;
    box.appendChild(buildChipSection(t("Желаемый результат"), m.makeup_goals, (id) => d.makeup_goals.includes(id), (id) => toggleInArray(d.makeup_goals, id)));
    box.appendChild(buildChipSection(t("Финиш"), m.makeup_finishes, (id) => d.makeup_finish === id, (id) => { d.makeup_finish = id; }));
    box.appendChild(buildChipSection(t("Покрытие"), m.makeup_coverages, (id) => d.makeup_coverage === id, (id) => { d.makeup_coverage = id; }));

    const shadeBlock = document.createElement("div");
    shadeBlock.className = "field-block";
    shadeBlock.innerHTML = `
      <label class="field-label" for="wiz-shade-input">${t("Оттенок / подтон (если нужен тон или цвет для губ)")}</label>
      <input type="text" id="wiz-shade-input" value="${escapeHtml(d.makeup_shade_note || "")}" placeholder="${t("Например: светлый нейтральный, или оставьте пустым — мы не угадываем оттенок")}" />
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
    list.innerHTML = `<p class="muted">${t("Пока пусто. Можно пропустить и добавить средства позже на полке.")}</p>`;
    return;
  }
  list.innerHTML = usingItems
    .map(
      (it) => `
      <div class="pick-row">
        <div class="pick-row-info">
          <strong>${escapeHtml(it.name)}</strong>
          <span>${escapeHtml(domainLabel(it.domain))} · ${escapeHtml(slotLabel(it.category))}${it.ingredients_known ? "" : " " + t("· состав не указан")}</span>
        </div>
        <button type="button" class="btn-ghost btn-sm" data-remove-wiz-shelf="${it.id}">${t("Убрать")}</button>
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

  renderPriceTier(document.getElementById("wiz-tier"), document.getElementById("wiz-tier-hint"), state.draft.price_tier, (tier) => {
    state.draft.price_tier = tier;
    renderWizardStep4();
  });

  renderStoreChips(document.getElementById("wiz-stores"), state.draft.stores, (stores) => {
    state.draft.stores = stores;
    renderWizardStep4();
  });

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

/* An empty list means every store, so at least one chip is always on. */
function renderStoreChips(host, selected, onChange) {
  const all = state.metadata.stores.map((store) => store.id);
  const active = selected?.length ? selected : all;
  host.innerHTML = state.metadata.stores
    .map((store) => `<button type="button" class="chip ${active.includes(store.id) ? "selected" : ""}" data-store="${store.id}" aria-pressed="${active.includes(store.id)}">${escapeHtml(store.label)}</button>`)
    .join("");
  host.querySelectorAll("[data-store]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const id = btn.dataset.store;
      const next = active.includes(id) ? active.filter((x) => x !== id) : [...active, id];
      if (!next.length) return showToast(t("Нужен хотя бы один магазин"));
      onChange(next.length === all.length ? [] : next);
      host.querySelector(`[data-store="${id}"]`)?.focus();
    });
  });
}

async function submitWizard() {
  const btn = document.getElementById("wizard-next-btn");
  btn.disabled = true;
  btn.textContent = t("Подбираем набор...");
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
    showToast(t("Персональная рутина готова и сохранена"));
  } catch (err) {
    showToast(err.message);
  } finally {
    btn.disabled = false;
    btn.textContent = t("Собрать план");
  }
}

/* ==================== ROUTINE VIEW ==================== */
async function copyShoppingList() {
  if (!state.routine) return;
  const list = buildShoppingList(state.routine, formatMoneyFromUsd);
  if (!list) {
    showToast(t("Список покупок пуст"));
    return;
  }
  try {
    await navigator.clipboard.writeText(list);
    showToast(t("Список покупок скопирован"));
  } catch {
    window.prompt(t("Скопируйте список покупок"), list);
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

// The selected tab already says when; only unusual schedules need a caption.
const PLAIN_TIMES = /^(утром|вечером|утром и вечером|ежедневно)$/i;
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

/* One product line: photo, name, price, main action. Everything else opens below it. */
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

function describeRoutineItem(s) {
  const owned = s.status === "owned";
  const typeNote = /тип (кожи|волос).*не указан/i;
  const reason = (s.match_reasons || []).find((text) => !typeNote.test(text));
  const limits = (s.data_limitations || []).filter((text) => !typeNote.test(text));
  const variant = renderVariantLine(s);
  const known = state.catalog.find((p) => p.id === s.product_id);
  const ingredients = s.ingredients_known ? (known?.key_ingredients_ru || s.key_ingredients || []).map(tr).join(", ") : "";
  const facts = [
    [t("Когда"), tr(s.usage_time)],
    [t("Почему"), owned ? t("Уже есть у вас") : tr((reason || "").replace(/^Для чего: /, ""))],
    [t("В составе"), ingredients || (s.ingredients_known ? "" : t("Не указан, совместимость не проверена"))],
    [t("Для кого"), s.gender_focus && s.gender_focus !== "unisex" ? t(FOCUS_LABELS[s.gender_focus]) : ""],
    [t("Цена"), owned ? "" : [t("Ориентир каталога"), s.store_name].filter(Boolean).join(", ")],
    [t("Хватит"), s.estimated_days_supply ? [t("Примерно на {days} {days|день|дня|дней}", { days: s.estimated_days_supply }), !owned && s.monthly_cost_usd ? t("это {money} в месяц", { money: formatMoneyFromUsd(s.monthly_cost_usd) }) : ""].filter(Boolean).join(", ") : ""],
  ];
  const ownBtn = owned ? "" : `
    <button type="button" class="btn-ghost btn-sm" data-action="bought" data-pid="${escapeHtml(s.product_id)}" data-name="${escapeHtml(s.name)}" data-price="${s.price_usd}">${t("Куплено")}</button>
    <button type="button" class="btn-ghost btn-sm" data-action="mark-owned" data-pid="${escapeHtml(s.product_id)}">${t("Уже есть")}</button>`;
  return {
    key: `step-${s.slot}`,
    item: s,
    title: s.name,
    sub: [slotLabel(s.slot), s.size_ml ? variant.split(", ")[0].replace(" ", "\u00a0") : "", s.is_pinned ? t("закреплено") : ""].filter(Boolean).join(", "),
    price: owned ? `<span class="muted">${t("Есть")}</span>` : formatMoneyFromUsd(s.effective_cost_usd),
    quick: owned ? "" : renderStoreLinkHtml(s, "btn-link"),
    body: `
      ${renderFacts(facts)}
      ${limits.map((text) => `<p class="limitation-note">${escapeHtml(tr(text))}</p>`).join("")}
      <div class="item-actions">
        <span class="only-mobile">${owned ? "" : renderStoreLinkHtml(s, "btn-primary btn-sm")}</span>
        ${ownBtn}
        <button type="button" class="btn-ghost btn-sm" data-action="replace" data-slot="${escapeHtml(s.slot)}" data-pid="${escapeHtml(s.product_id)}">${t("Заменить")}</button>
        ${owned ? "" : `<button type="button" class="btn-ghost btn-sm" data-action="prices" data-pid="${escapeHtml(s.product_id)}">${t("Сравнить цены")}</button>`}
        ${owned ? "" : `<button type="button" class="btn-ghost btn-sm" data-action="pin" data-slot="${escapeHtml(s.slot)}" data-pid="${escapeHtml(s.product_id)}" data-pinned="${s.is_pinned ? "1" : "0"}">${s.is_pinned ? t("Открепить") : t("Закрепить")}</button>`}
        <button type="button" class="btn-ghost btn-sm" data-action="dislike" data-slot="${escapeHtml(s.slot)}" data-pid="${escapeHtml(s.product_id)}" data-name="${escapeHtml(s.name)}">${t("Не подошло")}</button>
        <button type="button" class="btn-ghost btn-sm" data-action="report" data-pid="${escapeHtml(s.product_id || "")}" data-name="${escapeHtml(s.name)}">${t("Сообщить об ошибке")}</button>
      </div>`,
  };
}
const renderRoutineItem = (s) => renderItem(describeRoutineItem(s));

/* A product opened from the cabinet: picture, facts and the same actions as in the list. */
function openItemSheet({ item, title, sub, price, body }, bind) {
  document.getElementById("item-modal-title").textContent = title;
  const host = document.getElementById("item-modal-body");
  host.innerHTML = `
    <div class="item-sheet-top">
      ${renderPackTile(item)}
      <div><p class="muted">${escapeHtml(sub)}</p>${price ? `<p class="item-sheet-price">${price}</p>` : ""}</div>
    </div>
    ${body}`;
  bind(host);
  // Every action closes the sheet first: the plan is redrawn under it.
  host.querySelectorAll("button").forEach((btn) => btn.addEventListener("click", () => closeModal("item-modal"), { capture: true }));
  openModal("item-modal");
}

/* The budget is a limit. When most of it is left, say why and offer pricier products of known brands. */
function renderBudgetNote(r) {
  const note = document.getElementById("plan-budget-note");
  const left = r.budget_usd - r.total_new_spend_usd;
  const show = r.total_new_spend_usd > 0 && left > r.budget_usd * 0.4 && (state.profile?.price_tier || "balanced") !== "premium";
  note.classList.toggle("hidden", !show);
  if (!show) return;
  note.innerHTML = `${escapeHtml(t("Бюджет — это предел, а не сумма, которую нужно потратить. Подходящие средства стоят меньше, остальные {left} остаются у вас.", { left: formatMoneyFromUsd(left) }))}
    <button type="button" class="btn-link" id="plan-premium-btn">${t("Подобрать премиальные марки")}</button>`;
  document.getElementById("plan-premium-btn").addEventListener("click", () => savePriceTier("premium"));
}

function renderRoutineView() {
  renderWizard();
  document.getElementById("routine-empty")?.classList.toggle("hidden", state.wizardOpen || Boolean(state.routine));
  if (state.wizardOpen || !state.routine) return;

  const r = state.routine;

  // Incomplete routine banner
  const incAlert = document.getElementById("incomplete-alert");
  if (!r.is_complete_routine) {
    incAlert.classList.remove("hidden");
    const absent = r.unavailable_slot_labels || [];
    const allAbsent = absent.length === (r.missing_slot_labels || []).length;
    document.getElementById("incomplete-title").textContent = allAbsent
      ? t("Для некоторых шагов нет подходящих средств")
      : t("Бюджета не хватило на все базовые шаги");
    document.getElementById("incomplete-missing-text").textContent =
      t("Не вошли: {list}.", { list: (r.missing_slot_labels || []).map(tr).join(", ").toLowerCase().replace("spf", "SPF") });
    document.getElementById("incomplete-solutions-list").innerHTML = (r.budget_solutions || [])
      .slice(0, 1) // the first one names the exact amount
      .map((s) => `<p>${escapeHtml(s)}</p>`)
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
    ? t("{totalNewSpend} за {buyCount} {buyCount|средство|средства|средств}", { totalNewSpend: formatMoneyFromUsd(r.total_new_spend_usd), buyCount })
    : t("Докупать ничего не нужно");
  document.getElementById("plan-remaining").textContent = [
    t("Бюджет {budget}", { budget: formatMoneyFromUsd(r.budget_usd) }),
    ownedCount ? t("{ownedCount} {ownedCount|средство|средства|средств} уже есть", { ownedCount }) : "",
  ].filter(Boolean).join(", ");
  renderBudgetNote(r);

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
            ? t("{slotLabel}: убрано {previousProduct}", { slotLabel: slotLabel(d.slot), previousProduct: d.previous_product })
            : d.action === "added"
            ? t("{slotLabel}: добавлено {newProduct}", { slotLabel: slotLabel(d.slot), newProduct: d.new_product })
            : `${slotLabel(d.slot)}: ${d.previous_product} → ${d.new_product}`;
        return `
          <div class="diff-row">
            <div>
              <strong>${escapeHtml(title)}</strong>
              <div class="muted small">${escapeHtml(tr(d.reason))}</div>
            </div>
            <span class="diff-delta">${escapeHtml(tr(d.display_delta || ""))}</span>
          </div>
        `;
      })
      .join("");
  } else {
    diffBox.classList.add("hidden");
  }

  // The cabinet: everything by zones, or only what the morning and the evening need, in order
  const stepBySlot = new Map(r.steps.map((s) => [s.slot, s]));
  const onBoard = (s, extra) => ({
    ...s, category: s.slot, key: `step-${s.slot}`, tag: tagLabel(s.slot),
    tagNote: s.status === "owned" ? t("Есть") : formatMoneyFromUsd(s.effective_cost_usd), ...extra,
  });
  const inOrder = (items) => [{
    domain: "", title: "",
    items: (items || []).filter((it) => stepBySlot.has(it.slot)).map((it, i) =>
      onBoard(stepBySlot.get(it.slot), { order: i + 1, tagNote: PLAIN_TIMES.test(it.usage_note || "") ? "" : it.usage_note })),
  }].filter((zone) => zone.items.length);
  const blocks = [
    [t("По зонам"), groupByZone(r.steps.map((s) => onBoard(s)))],
    [t("Утро"), inOrder(r.schedule?.am)],
    [t("Вечер"), inOrder(r.schedule?.pm)],
  ].filter(([, zones]) => zones.length);
  const current = blocks[state.scheduleTime] || blocks[0];
  const tabs = document.getElementById("schedule-tabs");
  tabs.innerHTML = blocks
    .map(([name]) => `<button type="button" class="pill ${name === current?.[0] ? "active" : ""}" aria-pressed="${name === current?.[0]}">${name}</button>`)
    .join("");
  [...tabs.children].forEach((btn, i) => btn.addEventListener("click", () => {
    state.scheduleTime = i; // the position: the name changes with the language
    renderRoutineView();
    tabs.children[i].focus();
  }));
  const schedHost = document.getElementById("schedule-sections");
  schedHost.innerHTML = renderCabinet(current?.[1] || []);
  schedHost.closest(".plan-section").hidden = !blocks.length;
  schedHost.querySelectorAll("[data-open-item]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const step = r.steps.find((s) => `step-${s.slot}` === btn.dataset.openItem);
      openItemSheet(describeRoutineItem(step), (host) =>
        host.querySelectorAll("[data-action]").forEach((b) => b.addEventListener("click", () => handleCardAction(b))));
    });
  });

  // Shopping list grouped by area — horizontal carousel up to 8 products + "More" card to category search
  const ROUTINE_GROUP_CARD_LIMIT = 8;
  const grid = document.getElementById("routine-cards-grid");
  document.getElementById("routine-filter-pills").classList.toggle("hidden", !ownedCount);
  if (!ownedCount && state.routineFilter !== "all") {
    state.routineFilter = "all";
    document.querySelectorAll("#routine-filter-pills .pill").forEach((b) => b.classList.toggle("active", b.dataset.rfilter === "all"));
  }
  const filteredSteps = r.steps.filter((s) =>
    state.routineFilter === "all" ? true : s.status === state.routineFilter
  );
  const groups = ZONE_ORDER.filter((domain) => filteredSteps.some((s) => s.domain === domain));
  const storeSlug = (name) => ({
    "Kaspi.kz": "kaspi",
    "Золотое Яблоко": "goldapple",
    "Ozon": "ozon",
    "Wildberries": "wildberries",
    "Mon Amie": "monamie",
    "MAKEUP": "makeup",
  }[name] || "default");

  const audience = currentAudience();
  const hiddenGender = audience === "female" ? "masculine" : audience === "male" ? "feminine" : "";
  const avoidances = new Set(state.profile?.avoidances || []);
  const chosenStores = new Set((state.profile?.stores || []).map((id) => state.metadata?.stores?.find((st) => st.id === id)?.label).filter(Boolean));
  const dislikedIds = new Set(state.shelf.filter((it) => it.status === "disliked" && it.product_id).map((it) => it.product_id));
  const shelfUsingIds = new Set(state.shelf.filter((it) => it.status === "using" && it.product_id).map((it) => it.product_id));

  const pickCategoryExtras = (domain, excludeIds, need) => {
    if (need <= 0 || state.routineFilter === "owned") return [];
    const candidates = (state.catalog || []).filter((p) => {
      if (p.domain !== domain || excludeIds.has(p.id) || dislikedIds.has(p.id)) return false;
      if (hiddenGender && p.gender_focus === hiddenGender) return false;
      if (blockReason(p.id)) return false;
      if (avoidances.size && (p.avoid_for || []).some((flag) => flag !== "fragrance_sensitive" || domain !== "fragrance" ? avoidances.has(flag) : false)) return false;
      if (chosenStores.size && p.store_name && !chosenStores.has(p.store_name)) return false;
      return true;
    });
    candidates.sort((a, b) => (a.image_url ? 0 : 1) - (b.image_url ? 0 : 1) || (b.rating || 0) - (a.rating || 0) || a.price_usd - b.price_usd);
    return candidates.slice(0, need);
  };

  const renderRoutineCard = (s) => {
    const owned = s.status === "owned";
    const variant = renderVariantLine(s).split(", ")[0];
    const sub = [slotLabel(s.slot), s.size_ml ? variant.replace(" ", "\u00a0") : ""].filter(Boolean).join(" · ");
    const priceHtml = owned ? `<span class="muted">${t("Уже есть")}</span>` : formatMoneyFromUsd(s.effective_cost_usd);
    const known = state.catalog.find((p) => p.id === s.product_id);
    const brand = s.brand || known?.brand || "";
    const badgeHtml = owned
      ? `<span class="routine-card-badge">${t("Уже есть")}</span>`
      : s.store_name
      ? `<span class="store-badge store-${storeSlug(s.store_name)}" translate="no"><i aria-hidden="true"></i>${escapeHtml(s.store_name)}</span>`
      : "";
    return `
      <article class="catalog-card routine-card">
        <button type="button" class="catalog-art routine-card-trigger tone-${escapeHtml(s.domain)}" data-open-routine-slot="${escapeHtml(s.slot)}" aria-label="${escapeHtml(s.name)}">
          ${badgeHtml}
          ${s.is_pinned ? `<span class="rating-badge">${t("закреплено")}</span>` : ""}
          ${renderPack(s)}
        </button>
        <div class="catalog-card-body">
          ${brand ? `<div class="catalog-card-brand" translate="no">${escapeHtml(brand)}</div>` : ""}
          <button type="button" class="catalog-card-title routine-card-title-btn" data-open-routine-slot="${escapeHtml(s.slot)}">${escapeHtml(s.name)}</button>
          <div class="catalog-card-meta">${escapeHtml(sub)}</div>
          <span class="routine-card-tag routine-card-tag-plan">${t("В плане")}</span>
          <div class="catalog-card-actions">
            <span class="item-price">${priceHtml}</span>
            ${owned
              ? `<button type="button" class="btn-link" data-open-routine-slot="${escapeHtml(s.slot)}">${t("Подробнее")}</button>`
              : renderStoreLinkHtml(s, "btn-link")}
          </div>
        </div>
      </article>`;
  };

  const renderExtraCatalogCard = (p) => {
    const onShelf = shelfUsingIds.has(p.id);
    const variant = renderVariantLine(p).split(", ")[0];
    const sub = [slotLabel(p.category), variant].filter(Boolean).join(" · ");
    return `
      <article class="catalog-card routine-card routine-card-extra">
        <div class="catalog-art tone-${escapeHtml(p.domain)}">
          ${p.store_name ? `<span class="store-badge store-${storeSlug(p.store_name)}" translate="no"><i aria-hidden="true"></i>${escapeHtml(p.store_name)}</span>` : ""}
          ${p.rating ? `<span class="rating-badge" aria-hidden="true">★ ${Number(p.rating).toFixed(1)}</span>` : ""}
          ${renderPack(p)}
        </div>
        <div class="catalog-card-body">
          ${p.brand ? `<div class="catalog-card-brand" translate="no">${escapeHtml(p.brand)}</div>` : ""}
          <div class="catalog-card-title">${p.product_url
            ? `<a href="${escapeHtml(p.product_url)}" target="_blank" rel="noopener noreferrer" title="${t("Открыть в магазине")}">${escapeHtml(p.name)}</a>`
            : escapeHtml(p.name)}</div>
          <div class="catalog-card-meta">${escapeHtml(sub)}</div>
          <span class="routine-card-tag">${t("Из каталога")}</span>
          <div class="catalog-card-actions">
            <span class="item-price">${formatMoneyFromUsd(p.price_usd)}</span>
            ${onShelf
              ? `<span class="catalog-on-shelf">${t("На полке")}</span>`
              : `<button type="button" class="btn-secondary catalog-add-btn" data-carousel-add="${escapeHtml(p.id)}">${t("На полку")}</button>`}
          </div>
        </div>
      </article>`;
  };

  grid.innerHTML = groups.length
    ? groups.map((domain) => {
        const steps = filteredSteps.filter((s) => s.domain === domain);
        const visibleSteps = steps.slice(0, ROUTINE_GROUP_CARD_LIMIT);
        const usedIds = new Set(steps.map((s) => s.product_id).filter(Boolean));
        const extras = pickCategoryExtras(domain, usedIds, ROUTINE_GROUP_CARD_LIMIT - visibleSteps.length);
        const domTitle = domainLabel(domain);
        const moreCard = `
          <button type="button" class="more-search-card" data-search-domain="${escapeHtml(domain)}">
            <span class="more-search-icon" aria-hidden="true">
              <svg viewBox="0 0 24 24"><circle cx="11" cy="11" r="6.5"/><path d="M16 16l4.5 4.5M11 8v6M8 11h6"/></svg>
            </span>
            <strong>${t("Больше")}</strong>
            <span>${t("Все товары категории в поиске")}</span>
          </button>`;
        const cardsHtml = visibleSteps.map(renderRoutineCard).join("") + extras.map(renderExtraCatalogCard).join("") + moreCard;
        return `
          <div class="item-group">
            <div class="item-group-head">
              <h3>${escapeHtml(domTitle)}</h3>
              <span class="muted small">${t("В плане: {n}", { n: steps.length })}</span>
            </div>
            ${renderHorizontalSlider(cardsHtml, domTitle)}
          </div>`;
      }).join("")
    : `<p class="muted">${t("В этом фильтре средств нет.")}</p>`;

  grid.querySelectorAll("[data-open-routine-slot]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const step = r.steps.find((s) => s.slot === btn.dataset.openRoutineSlot);
      if (!step) return;
      openItemSheet(describeRoutineItem(step), (host) =>
        host.querySelectorAll("[data-action]").forEach((b) => b.addEventListener("click", () => handleCardAction(b))));
    });
  });
  grid.querySelectorAll("[data-carousel-add]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      btn.disabled = true;
      await addSearchProductToShelf(btn.dataset.carouselAdd, "using");
    });
  });
  grid.querySelectorAll("[data-search-domain]").forEach((btn) => {
    btn.addEventListener("click", () => openSearchPage({ domain: btn.dataset.searchDomain }));
  });
  bindHorizontalSliders(grid);

  // Compatibility & Notices
  const compatCard = document.getElementById("compatibility-card");
  const compatContent = document.getElementById("compatibility-content");
  const itemsHtml = [];

  if (allergies().length) {
    itemsHtml.push(`<p class="plan-note">${t("Учтены аллергии: {list}. В каталоге указаны не все компоненты, проверьте состав на упаковке.", { list: escapeHtml(allergies().map((m) => m.text).join(", ")) })}</p>`);
  }
  const unknown = [["skincare", "skin_type", msg("Указать тип кожи")], ["haircare", "hair_type", msg("Указать тип волос")]]
    .filter(([domain, key]) => state.profile?.domains?.includes(domain) && (!state.profile[key] || state.profile[key] === "unknown"))
    .map(([, , label]) => label);
  if (unknown.length) {
    itemsHtml.push(`<p class="plan-note">${t("Подбор универсальный.")} <button type="button" class="btn-link" data-specify>${t(unknown.length > 1 ? msg("Указать тип кожи и волос") : unknown[0])}</button></p>`);
  }
  for (const c of r.conflicts || []) {
    itemsHtml.push(`
      <div class="alert ${c.severity === "high" ? "alert-danger" : "alert-warning"}">
        <div class="alert-title">${escapeHtml(tr(c.title))}</div>
        <div>${escapeHtml(tr(c.explanation))}</div>
        ${c.resolution ? `<div><strong>${t("Что сделать:")}</strong> ${escapeHtml(tr(c.resolution))}</div>` : ""}
        <div class="alert-actions">
        ${r.steps.filter(s => c.products.includes(s.name) && s.status === "recommended").map(s =>
          `<button type="button" class="btn-secondary btn-sm" data-fix="${escapeHtml(s.slot)}" data-pid="${escapeHtml(s.product_id)}" title="${escapeHtml(s.name)}">${t("Заменить: {slot}", { slot: escapeHtml(slotLabel(s.slot).toLowerCase()) })}</button>`).join("")}
        </div>
      </div>
    `);
  }
  const resolvedNotes = [];
  for (const w of r.warnings || []) {
    if (w.startsWith("Неполный набор")) continue; // already shown in the banner above
    if (w.startsWith("Для совместимости")) resolvedNotes.push(w); // solved already, kept in the fold
    else itemsHtml.push(`<p class="alert alert-warning">${escapeHtml(tr(w))}</p>`);
  }
  const notices = document.getElementById("plan-notices");
  notices.innerHTML = itemsHtml.join("");
  notices.querySelectorAll("[data-specify]").forEach(btn => btn.onclick = () => openWizard(2));
  notices.querySelectorAll("[data-fix]").forEach(btn => btn.onclick = () => openReplaceModal(btn.dataset.fix, btn.dataset.pid));
  itemsHtml.length = 0;
  resolvedNotes.forEach((w) => itemsHtml.push(`<p class="pairing">${escapeHtml(tr(w))}</p>`));
  for (const syn of r.synergies || []) {
    itemsHtml.push(`
      <p class="pairing"><strong>${escapeHtml(tr(syn.title))}.</strong> ${escapeHtml(tr(syn.explanation))}</p>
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
  if (action === "prices") return openPrices({ product_id: btn.dataset.pid });
  if (action === "report") {
    openFeedbackModal({ category: "catalog", productId: btn.dataset.pid || null, productName: btn.dataset.name || "" });
    return;
  }
  if (action === "bought") {
    openPurchase({ productId: btn.dataset.pid, name: btn.dataset.name, priceUsd: Number(btn.dataset.price) });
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
      showToast(t("Перенесено на «Мою полку» и исключено из новых расходов"));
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
      showToast(currentlyPinned ? t("Средство откреплено") : t("Средство закреплено — сохранится при перерасчёте бюджета"));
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
      showToast(t("Отмечено как «Не подошло» и заменено в рутине"));
    } catch (err) {
      showToast(err.message);
    }
  }
}

/* ==================== SINGLE-SLOT REPLACE MODAL ==================== */
async function openReplaceModal(slot, currentPid) {
  const modal = document.getElementById("replace-modal");
  document.getElementById("replace-modal-title").textContent = t("Заменить: {slot}", { slot: slotLabel(slot) });
  const list = document.getElementById("replace-alternatives-list");
  list.innerHTML = `<p class="muted">${t("Подбираем альтернативы...")}</p>`;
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
      list.innerHTML = `<p class="muted">${t("В текущем бюджете и с этими фильтрами нет подходящих замен.")}</p>`;
      return;
    }
    list.innerHTML = alts
      .map(
        (a) => `
        <div class="alt-card">
          ${renderPackTile({ ...a, slot, domain: state.metadata.slots[slot]?.domain })}
          <div class="alt-main">
            ${a.product_url ? `<a class="alt-name" href="${escapeHtml(a.product_url)}" target="_blank" rel="noopener noreferrer" title="${t("Открыть в магазине")}">${escapeHtml(a.name)}</a>` : `<span class="alt-name">${escapeHtml(a.name)}</span>`}
            <span class="muted">${escapeHtml([renderVariantLine(a).split(", ")[0], ...(a.differences || []).filter((d) => !/^акцент/i.test(d)).map((d) => tr(d).charAt(0).toLowerCase() + tr(d).slice(1))].filter(Boolean).join(", "))}</span>
            ${(a.data_limitations || []).filter((text) => !/не указан/i.test(text)).slice(0, 1).map((text) => `<span class="muted">${escapeHtml(tr(text))}</span>`).join("")}
          </div>
          <span class="item-price">${escapeHtml(a.display_price)}</span>
          <div class="item-quick">
            <button type="button" class="btn-link" data-choose-alt="${escapeHtml(a.product_id)}">${t("Выбрать")}</button>
          </div>
        </div>
      `
      )
      .join("") + `<p class="price-note">${catalogPriceNote()}</p>`;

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
          showToast(t("Шаг заменён и закреплён — остальная рутина сохранена"));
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
function renderShelfView() {
  const host = document.getElementById("shelf-items-list");
  // Only statuses that hold something get a tab.
  const tabs = [...document.querySelectorAll("#shelf-filter-pills .pill")];
  const filled = tabs.filter((b) => state.shelf.some((it) => it.status === b.dataset.sfilter));
  if (filled.length && !filled.some((b) => b.dataset.sfilter === state.shelfFilter)) {
    state.shelfFilter = filled[0].dataset.sfilter;
  }
  tabs.forEach((b) => {
    pressPill(b, b.dataset.sfilter === state.shelfFilter);
    b.classList.toggle("hidden", !filled.includes(b));
  });
  const onlyOwned = filled.length === 1 && filled[0].dataset.sfilter === "using";
  document.getElementById("shelf-filter-pills").classList.toggle("hidden", !filled.length || onlyOwned);
  const filtered = state.shelf.filter((it) =>
    state.shelfFilter === "all" ? true : it.status === state.shelfFilter
  );

  // What is in use or planned stands in the cabinet. Finished and rejected products are a plain list.
  const standing = !filled.length || ["using", "wishlist"].includes(state.shelfFilter);
  const cabinet = document.getElementById("shelf-cabinet");
  host.innerHTML = standing ? "" : filtered.map((it) => renderItem(describeShelfItem(it))).join("");
  if (standing) {
    const zones = ZONE_ORDER.map((domain) => ({
      domain,
      title: t(ZONE_LABELS[domain]),
      items: [
        ...filtered.filter((it) => it.domain === domain).map((it) => ({
          ...it, key: it.id, tag: tagLabel(it.category), tagNote: it.status !== "using" ? "" : !it.in_active_routine ? t("Не в плане")
            : endOf(it.id)?.days_left <= state.today?.soon_days ? (endOf(it.id).days_left ? t("Ещё {daysLeft} дн.", { daysLeft: endOf(it.id).days_left }) : t("Закончилось")) : "",
        })),
        ...(state.shelfFilter === "using" ? [{ add: true, domain }] : []),
      ],
    })).filter((zone) => zone.items.length);
    cabinet.innerHTML = renderCabinet(zones);
  } else {
    cabinet.innerHTML = "";
  }
  cabinet.querySelectorAll("[data-add-zone]").forEach((btn) => {
    btn.addEventListener("click", () => openAddProductModal(`domain:${btn.dataset.addZone}`));
  });
  cabinet.querySelectorAll("[data-open-item]").forEach((btn) => {
    btn.addEventListener("click", () => {
      openItemSheet(describeShelfItem(state.shelf.find((it) => it.id === btn.dataset.openItem)), bindShelfActions);
    });
  });
  bindItemToggles(host);
  bindShelfActions(host);
}

function describeShelfItem(it) {
  const left = it.status === "using" ? endText(endOf(it.id)) : "";
  const facts = [
    [t("Цена"), it.price_usd != null ? ownPriceLabel(it) : ""],
    [t("Открыто"), it.opened_date ? dayText(it.opened_date) : ""],
    [t("Запас"), left || (it.estimated_days_supply ? t("Примерно на {days} {days|день|дня|дней}", { days: it.estimated_days_supply }) : "")],
    [t("Аллергия"), it.allergy_hits?.length ? t("Есть «{list}» из вашего списка", { list: it.allergy_hits.join(", ") }) : ""],
    [t("Состав"), it.ingredients_known ? "" : t("Не указан, совместимость не проверена")],
    [t("Заметка"), it.notes],
  ];
  const paused = it.status === "using" && !it.in_active_routine;
  return {
    key: `shelf-${it.id}`,
    item: it,
    title: it.name,
    sub: [slotLabel(it.category), renderVariantLine(it)].filter(Boolean).join(", "),
    price: paused ? `<span class="muted">${t("Не в плане")}</span>` : "",
    body: `
      ${renderFacts(facts)}
      <div class="item-actions">
        ${it.status === "using" && endOf(it.id)?.analog_saving_usd ? `<button type="button" class="btn-ghost btn-sm" data-analogs="${it.id}">${t("Найти дешевле")}</button>` : ""}
        <button type="button" class="btn-ghost btn-sm" data-composition="${it.id}">${t("Разобрать состав")}</button>
        <button type="button" class="btn-ghost btn-sm" data-prices="${it.id}">${t("Сравнить цены")}</button>
        <button type="button" class="btn-ghost btn-sm" data-bought="${it.id}">${it.status === "wishlist" ? t("Куплено") : t("Куплено снова")}</button>
        ${it.status !== "using"
          ? `<button type="button" class="btn-ghost btn-sm" data-shelf-status="using" data-id="${it.id}">${t("Снова использую")}</button>`
          : `<button type="button" class="btn-ghost btn-sm" data-shelf-toggle-active="${it.in_active_routine ? "0" : "1"}" data-id="${it.id}">${it.in_active_routine ? t("Убрать из плана") : t("Вернуть в план")}</button>`}
        ${it.status !== "finished" ? `<button type="button" class="btn-ghost btn-sm" data-shelf-status="finished" data-id="${it.id}">${t("Закончилось")}</button>` : ""}
        ${it.status !== "disliked" ? `<button type="button" class="btn-ghost btn-sm" data-shelf-status="disliked" data-id="${it.id}">${t("Не подошло")}</button>` : ""}
        <button type="button" class="btn-ghost btn-sm" data-shelf-edit="${it.id}">${t("Изменить")}</button>
        ${it.status === "using" ? "" : renderStoreLinkHtml(it, "btn-ghost btn-sm")}
        <button type="button" class="btn-ghost btn-sm danger-text" data-shelf-delete="${it.id}">${t("Удалить")}</button>
      </div>`,
  };
}

function bindShelfActions(host) {
  host.querySelectorAll("[data-analogs]").forEach((btn) => btn.addEventListener("click", () => openAnalogs(btn.dataset.analogs)));
  host.querySelectorAll("[data-composition]").forEach((btn) => btn.addEventListener("click", () => openComposition(shelfItem(btn.dataset.composition))));
  host.querySelectorAll("[data-prices]").forEach((btn) => btn.addEventListener("click", () => openPrices({ shelf_item_id: btn.dataset.prices })));
  host.querySelectorAll("[data-bought]").forEach((btn) => btn.addEventListener("click", () => {
    const it = shelfItem(btn.dataset.bought);
    openPurchase({ shelfId: it.id, name: it.name, priceUsd: it.price_usd });
  }));
  host.querySelectorAll("[data-shelf-status]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const status = btn.dataset.shelfStatus;
      await api(`/api/shelf/${btn.dataset.id}`, {
        method: "PATCH",
        body: JSON.stringify({ status, in_active_routine: status === "using" }),
      });
      await reloadWorkspace();
      showToast(t("Статус обновлён: {status}", { status: t(STATUS_LABELS_RU[status]) }));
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
      showToast(active ? t("Средство снова учитывается в рутине") : t("Убрано из активной рутины (история сохранена)"));
    });
  });

  host.querySelectorAll("[data-shelf-edit]").forEach((btn) => {
    btn.addEventListener("click", () => openEditShelfModal(btn.dataset.shelfEdit));
  });

  host.querySelectorAll("[data-shelf-delete]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      await api(`/api/shelf/${btn.dataset.shelfDelete}`, { method: "DELETE" });
      await reloadWorkspace();
      showToast(t("Средство удалено с полки"));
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
  document.getElementById("cat-audience-filter").value = currentAudience();
  document.getElementById("scan-status").textContent = "";
  document.getElementById("barcode-input").value = "";
  scannedIngredients = "";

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
  const storeFilter = document.getElementById("cat-store-filter").value;
  if (storeFilter) params.set("store", storeFilter);
  params.set("gender", document.getElementById("cat-audience-filter").value);
  if (cq.brand) params.set("brand", cq.brand);
  if (cq.maxPrice !== "" && Number(cq.maxPrice) >= 0) {
    params.set("max_price_display", String(Number(cq.maxPrice)));
  }

  const listEl = document.getElementById("add-catalog-list");
  const loadMoreBtn = document.getElementById("cat-load-more-btn");
  if (!append) {
    listEl.innerHTML = `<p class="muted small">${t("Загружаем каталог...")}</p>`;
  } else {
    loadMoreBtn.disabled = true;
    loadMoreBtn.textContent = t("Загружаем...");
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
  const opts = [`<option value="">${t("Все бренды")}</option>`]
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

  const storeVal = document.getElementById("cat-store-filter")?.value || "";
  const hasFilters = Boolean(cq.q || cq.catValue || cq.brand || storeVal || cq.maxPrice !== "" || cq.sort !== "default");
  if (resetBtn) resetBtn.classList.toggle("hidden", !hasFilters);

  if (countEl) {
    countEl.textContent =
      cq.totalCount > 0
        ? t("{count} {count|товар|товара|товаров}", { count: cq.totalCount })
        : "";
  }

  if (!cq.items.length) {
    list.innerHTML =
      `<p class="muted">${t("Ничего не нашлось. Измените фильтры или нажмите «Добавить своё».")}</p>`;
    loadMoreBtn.classList.add("hidden");
    return;
  }

  const shelfUsingIds = new Set(state.shelf.filter((s) => s.status === "using" && s.product_id).map((s) => s.product_id));
  const storeSlug = (name) => ({
    "Kaspi.kz": "kaspi",
    "Золотое Яблоко": "goldapple",
    "Ozon": "ozon",
    "Wildberries": "wildberries",
    "Mon Amie": "monamie",
    "MAKEUP": "makeup",
  }[name] || "default");

  list.innerHTML = cq.items
    .map((p) => {
      const onShelf = shelfUsingIds.has(p.id);
      const variant = renderVariantLine(p).split(", ")[0];
      const metaLine = [slotLabel(p.category), variant, p.gender_focus === "unisex" ? "" : t(FOCUS_LABELS[p.gender_focus]).toLowerCase()].filter(Boolean).join(" · ");
      const ratingText = p.rating ? `★ ${Number(p.rating).toFixed(1)}` : "";
      const storeLabel = p.store_name || "";
      return `
        <article class="catalog-card">
          <div class="catalog-art tone-${escapeHtml(p.domain)}">
            ${storeLabel ? `<span class="store-badge store-${storeSlug(storeLabel)}" translate="no"><i aria-hidden="true"></i>${escapeHtml(storeLabel)}</span>` : ""}
            ${ratingText ? `<span class="rating-badge" aria-hidden="true">${escapeHtml(ratingText)}</span>` : ""}
            ${renderPack(p)}
          </div>
          <div class="catalog-card-body">
            ${p.brand ? `<div class="catalog-card-brand" translate="no">${escapeHtml(p.brand)}</div>` : ""}
            <div class="catalog-card-title">${p.product_url ? `<a href="${escapeHtml(p.product_url)}" target="_blank" rel="noopener noreferrer" title="${t("Открыть в магазине")}">${escapeHtml(p.name)}</a>` : escapeHtml(p.name)}</div>
            <div class="catalog-card-meta">${escapeHtml(metaLine)}${blockReason(p.id) ? `<br /><span class="danger-text">${t("Вам не подходит: {list}", { list: escapeHtml(blockReason(p.id)) })}</span>` : ""}</div>
            <div class="catalog-card-actions">
              <span class="item-price">${escapeHtml(p.display_price || formatMoneyFromUsd(p.price_usd))}</span>
              ${onShelf
                ? `<span class="catalog-on-shelf">${t("На полке")}</span>`
                : `<button type="button" class="btn-secondary catalog-add-btn" data-quick-add="${escapeHtml(p.id)}">${t("На полку")}</button>`}
            </div>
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
    loadMoreBtn.textContent = t("Показать ещё");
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
    showToast(t("Средство добавлено на «Мою полку»"));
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
  box.innerHTML = `<p class="muted small">${t("Проверяем совпадения в каталоге...")}</p>`;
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
          <div class="alert-title">${escapeHtml(tr(res.message))}</div>
          <div class="inline-actions">
            <button type="button" class="btn-primary btn-sm" id="res-confirm-exact">${t("Добавить на полку")}</button>
            <button type="button" class="btn-secondary btn-sm" id="res-open-manual">${t("Это другое средство — добавить вручную")}</button>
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
          <div class="alert-title">${escapeHtml(tr(res.message))}</div>
        </div>
        <div class="stack-xs">
          ${res.candidates
            .map(
              (c) => `
              <div class="pick-row">
                <div class="pick-row-info">
                  <strong>${escapeHtml(c.name)}</strong>
                  <span>${escapeHtml(tr(c.domain_label))} · ${escapeHtml(tr(c.category_label))} · ${escapeHtml(c.display_price)}</span>
                </div>
                <button type="button" class="btn-primary btn-sm" data-pick-cand="${escapeHtml(c.product_id)}">${t("Это оно")}</button>
              </div>
            `
            )
            .join("")}
        </div>
        <button type="button" class="btn-secondary btn-sm" id="res-ambig-manual">${t("Ни один не подходит — добавить вручную")}</button>
      `;
      box.querySelectorAll("[data-pick-cand]").forEach((btn) => {
        btn.addEventListener("click", () => addCatalogProductToShelf(btn.dataset.pickCand));
      });
      document.getElementById("res-ambig-manual").addEventListener("click", () => showManualForm(q, res.suggested_category));
      return;
    }

    // needs_confirmation: unknown product -> NEVER auto-added, require manual category confirmation
    box.innerHTML = `<div class="alert alert-warning">${escapeHtml(tr(res.message))}</div>`;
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
    showToast(t("Введите название средства"));
    return;
  }
  if (!category) {
    showToast(t("Выберите категорию вручную перед сохранением"));
    return;
  }
  const status = document.getElementById("manual-status-select").value;
  const openedDate = document.getElementById("manual-opened-input").value || null;
  const paoRaw = document.getElementById("manual-pao-input").value;
  const notes = document.getElementById("manual-notes-input").value.trim();

  try {
    const saved = await api("/api/shelf", {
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
    if (scannedIngredients) {
      await api("/api/composition", { method: "POST", body: JSON.stringify({ text: scannedIngredients, shelf_item_id: saved.item.id }) });
    }
    await reloadWorkspace();
    if (state.wizardOpen && state.wizardStep === 3) renderWizardStep3();
    showToast(scannedIngredients ? t("Средство добавлено вместе с составом") : t("Средство добавлено вручную (состав не указан)"));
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
  document.getElementById("edit-shelf-price").value = it.price_usd != null ? usdToDisplayNumber(it.price_usd) : "";
  document.getElementById("edit-shelf-supply").value = it.estimated_days_supply || "";
  openModal("edit-shelf-modal");
}

/* ==================== CHAT VIEW ==================== */
function chatProducts(message) {
  const products = (message.product_ids || []).map(id => state.catalog.find(p => p.id === id)).filter(Boolean);
  if (!products.length) return "";
  return `<div class="chat-selection">${products.map((p, i) => `
    <article class="chat-product">
      ${renderPackTile(p)}
      <div>
        <strong>${i + 1}. ${escapeHtml(p.name)}</strong>
        <div class="small muted">${escapeHtml(renderVariantLine(p))} · ${formatMoneyFromUsd(p.price_usd)}</div>
        <div class="chat-product-actions">
          <button type="button" class="btn-link" data-chat-save="${escapeHtml(p.id)}" data-list="wish">${t("Хочу купить")}</button>
          <button type="button" class="btn-link" data-chat-save="${escapeHtml(p.id)}" data-list="using">${t("На полку")}</button>
          ${renderStoreLinkHtml(p, "btn-link")}
        </div>
      </div>
    </article>`).join("")}
    <small class="muted">${catalogPriceNote()}</small></div>`;
}

function renderChatView() {
  const banner = document.getElementById("chat-status-banner");
  banner.textContent = state.llmConfigured ? "" : t("ИИ-модель не подключена, отвечает помощник по каталогу.");
  document.getElementById("chat-quick-prompts").classList.toggle("hidden", Boolean(state.chat.length) || state.chatSending);

  document.getElementById("chat-clear-btn").classList.toggle("hidden", !state.chat.length);
  const box = document.getElementById("chat-messages");
  if (!state.chat.length && !state.chatSending) {
    box.innerHTML = `
      <div class="chat-empty">
        <p class="lead">${t("Что подберём сегодня?")}</p>
        <p class="muted">${t("Опишите уход и бюджет или попросите изменить профиль. Перед сохранением вы увидите все изменения.")}</p>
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
        m.ai_source === "llm_unavailable" ? t("Модель недоступна, ответ рассчитан по каталогу") : "";

      let proposalHtml = "";
      if (m.proposal) {
        const p = m.proposal;
        const pStatus = m.proposal_status || "pending";
        const navigation = p.actions?.[0]?.action_type === "navigate";
        const actionsList = (p.actions || [])
          .map((a) => {
            const headline = a.old_product_name && a.product_name
              ? `${a.old_product_name} → ${a.product_name}`
              : proposalName(a);
            const product = a.product_id && state.catalog.find(item => item.id === a.product_id);
            // The price is in the headline already, so drop it from the reason.
            const reason = capitalize(tr((a.reason || "").replace(/^[\d\s.,$₸]+\([^)]*\)\s*—\s*/, "")));
            const showReason = reason && a.reason !== headline;
            return `
              <div class="proposal-action-item">
                ${product ? renderPackTile(product) : ""}
                <strong>${escapeHtml(headline || tr(a.reason))}</strong>
                ${a.display_delta ? `<span class="muted proposal-delta">${escapeHtml(a.display_delta.split(" · ").map(tr).join(", "))}</span>` : ""}
                ${product ? renderStoreLinkHtml(product, "btn-link") : ""}
                ${showReason && headline ? `<div class="muted small">${escapeHtml(reason)}</div>` : ""}
              </div>
            `;
          })
          .join("");

        const controls =
          pStatus === "pending"
            ? `
              <div class="proposal-btns">
                <button type="button" class="btn-primary btn-sm" data-apply-proposal="${m.id}" data-decision="apply">${navigation ? t("Открыть") : t("Применить")}</button>
                <button type="button" class="btn-secondary btn-sm" data-apply-proposal="${m.id}" data-decision="reject">${t("Отклонить")}</button>
              </div>
            `
            : `<div class="muted">${pStatus === "applied" ? (navigation ? t("Раздел открыт") : t("Изменения применены")) : t("Предложение отклонено")}</div>`;

        proposalHtml = `
          <div class="proposal-card">
            <strong>${escapeHtml(tr(p.title))}</strong>
            <div class="small">${escapeHtml(tr(p.summary))}</div>
            ${actionsList}
            ${p.projected_spend_usd != null ? `<div class="muted small">${catalogPriceNote()}</div>` : ""}
            ${controls}
          </div>
        `;
      }

      return `
        <div class="chat-row assistant">
            <div class="chat-bubble assistant">
            ${sourceLabel ? `<span class="chat-source-tag">${escapeHtml(sourceLabel)}</span>` : ""}
            <div class="chat-msg-text">${chatText(m)}</div>
            ${chatProducts(m)}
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
          <div class="chat-progress">${t("Готовлю ответ, {clock} с", { clock: '<span id="chat-clock">0</span>' })}
          <button type="button" class="btn-link" id="chat-stop">${t("Остановить")}</button></div>
        </div>
      </div>
    `
    : "";

  box.innerHTML = rowsHtml + typingHtml;

  box.querySelectorAll("[data-chat-save]").forEach(btn => {
    btn.addEventListener("click", () => {
      const p = state.catalog.find(item => item.id === btn.dataset.chatSave);
      if (p && !state.chatSending) sendChatMessage(btn.dataset.list === "wish" ? t("Добавь {name} в избранное", { name: p.name }) : t("Добавь {name} на полку", { name: p.name }));
    });
  });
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
        const actions = res.message.proposal.actions;
        const target = actions.find(a => a.action_type === "navigate")?.slot;
        if (res.message.proposal_status !== "applied") showToast(t("Предложение отклонено"));
        else if (target && VIEWS.includes(target)) switchView(target);
        else showToast(actions.every(a => a.action_type === "remember") ? t("Запомнили") : t("Изменения сохранены"));
      } catch (err) {
        btn.disabled = false;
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
      ? t("Ответ остановлен.") : t("Не удалось получить ответ. Проверьте подключение и повторите запрос.");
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
function lookupMetaLabel(listKey, id, fallback = t("Не указано")) {
  if (!id || id === "unknown" || id === "unspecified") return fallback;
  return state.metadata?.[listKey]?.find((x) => x.id === id)?.label || id;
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
    btn.tabIndex = active ? 0 : -1;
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
    showToast(t("Аккаунт создан: {displayName}", { displayName: res.user.display_name }));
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
    state.wizardOpen = false;
    renderAll();
    showToast(t("С возвращением, {displayName}!", { displayName: res.user.display_name }));
  } catch (err) {
    showAuthError(err.message);
  } finally {
    btn.disabled = false;
  }
}

async function logoutAccount() {
  try {
    await api("/api/auth/logout", { method: "POST" });
  } catch {
    if (!confirm(t("Нет связи с сервером, сессия там ещё не закрыта. Выйти только в этом браузере?"))) return;
  }
  setAuthToken("");
  localStorage.removeItem(GUEST_MODE_STORAGE_KEY);
  // A fresh page keeps nothing of the previous person: plans, notes and photos are gone from memory too.
  try { sessionStorage.setItem(LOGGED_OUT_KEY, "1"); } catch { /* private mode */ }
  history.replaceState(null, "", "/");
  window.location.reload();
}

function greetAfterLogout() {
  try {
    if (!sessionStorage.getItem(LOGGED_OUT_KEY)) return;
    sessionStorage.removeItem(LOGGED_OUT_KEY);
  } catch { return; }
  openAuthModal("login");
  showToast(t("Вы вышли из аккаунта"));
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
    showToast(t("Выберите изображение в формате JPG, PNG или WebP"));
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
    img.onerror = () => showToast(t("Не удалось прочитать изображение"));
    img.src = reader.result;
  };
  reader.readAsDataURL(file);
}

async function saveCroppedAvatar() {
  const canvas = document.getElementById("avatar-crop-canvas");
  if (!canvas || !cropper.img) return;
  drawCropCanvas();
  // The photo waits in the form and is saved with the name, or dropped with "Cancel".
  state.avatarDraft = canvas.toDataURL("image/jpeg", 0.86);
  closeModal("avatar-crop-modal");
  renderIdentityUI();
  renderEditorNotes();
  document.getElementById("profile-avatar-btn").focus();
}

async function saveProfileIdentity(event) {
  event?.preventDefault();
  try {
    const res = await api("/api/workspace/identity", {
      method: "PUT",
      body: JSON.stringify({
        display_name: document.getElementById("profile-name-input").value.trim(),
        bio: document.getElementById("profile-bio-input").value.trim(),
        ...(typeof state.avatarDraft === "string" ? { avatar_data_url: state.avatarDraft } : {}),
        ...(state.avatarDraft === null ? { remove_avatar: true } : {}),
      }),
    });
    state.displayName = res.display_name || "";
    state.bio = res.bio || "";
    state.avatarDataUrl = res.avatar_data_url || null;
    state.avatarDraft = undefined;
    if (state.profile) state.profile.display_name = state.displayName;
    renderIdentityUI();
    renderChatView();
    toggleProfileEditor(false);
    showToast(t("Профиль сохранён"));
    return true;
  } catch (err) {
    showToast(err.message);
    return false; // the typed text stays in the form
  }
}

async function saveStores(stores) {
  try {
    const hadPlan = Boolean(state.routine);
    const ws = await api("/api/workspace/stores", { method: "PUT", body: JSON.stringify({ stores }) });
    applyWorkspaceState(ws);
    renderAll();
    showToast(hadPlan ? t("План собран заново из выбранных магазинов") : t("Магазины сохранены"));
  } catch (err) {
    showToast(err.message);
  }
}

/* ==================== SHARING ==================== */
const shareUrl = () => `${window.location.origin}/u/${state.share.token}`;
const isLocalSite = () => ["localhost", "127.0.0.1", "[::1]"].includes(window.location.hostname);
function shareSettings() {
  return Object.fromEntries([...document.querySelectorAll("[data-share]")].map((el) => [el.dataset.share, el.checked]));
}

function openShareModal() {
  const saved = state.share?.settings;
  if (saved) document.querySelectorAll("[data-share]").forEach((el) => { el.checked = Boolean(saved[el.dataset.share]); });
  renderShareLink();
  openModal("share-modal");
}

function renderShareLink() {
  const box = document.getElementById("share-link-box");
  if (!state.share) {
    box.innerHTML = `<div><button type="button" id="share-create-btn" class="btn-primary">${t("Создать ссылку")}</button></div>`;
    box.querySelector("button").addEventListener("click", saveShare);
    return;
  }
  box.innerHTML = `
    <div class="inline-form">
      <input type="text" id="share-link" readonly value="${escapeHtml(shareUrl())}" aria-label="${t("Ссылка на профиль")}">
      <button type="button" id="share-copy-btn" class="btn-primary">${t("Скопировать")}</button>
    </div>
    ${isLocalSite() ? `<p class="helper-note">${t("Сайт сейчас запущен только на этом компьютере, поэтому на других устройствах ссылка не откроется. Друзьям отправьте картинку.")}</p>` : ""}
    <div><button type="button" id="share-off-btn" class="btn-link danger-text">${t("Отключить ссылку")}</button></div>`;
  box.querySelector("#share-copy-btn").addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(shareUrl());
      showToast(t("Ссылка скопирована"));
    } catch {
      box.querySelector("#share-link").select();
      showToast(t("Нажмите Ctrl+C, чтобы скопировать"));
    }
  });
  box.querySelector("#share-off-btn").addEventListener("click", async () => {
    try {
      await api("/api/workspace/share", { method: "DELETE" });
      state.share = null;
      renderShareLink();
      showToast(t("Ссылка отключена и больше не открывается"));
    } catch (err) {
      showToast(err.message);
    }
  });
}

async function saveShare() {
  try {
    state.share = await api("/api/workspace/share", { method: "PUT", body: JSON.stringify(shareSettings()) });
    renderShareLink();
  } catch (err) {
    showToast(err.message);
  }
}

async function saveSharePicture() {
  const shown = shareSettings();
  const owned = shown.show_shelf ? state.shelf.filter((it) => it.status === "using") : [];
  const toBuy = shown.show_plan ? (state.routine?.steps || []).filter((s) => s.status === "recommended") : [];
  const items = [...owned, ...toBuy.map((s) => ({ ...s, category: s.slot }))].map((it) => ({ ...it, tag: tagLabel(it.category) }));
  if (!items.length) return showToast(t("Полка пока пустая, показывать нечего"));
  const btn = document.getElementById("share-picture-btn");
  btn.disabled = true;
  try {
    const blob = await drawShelfPicture({
      title: state.displayName ? t("Полка: {displayName}", { displayName: state.displayName }) : t("Моя полка"),
      subtitle: state.bio,
      zones: groupByZone(items),
    });
    const link = document.createElement("a");
    link.href = URL.createObjectURL(blob);
    link.download = "myselfcare-polka.png";
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 10_000);
    showToast(t("Картинка сохранена в загрузки"));
  } finally {
    btn.disabled = false;
  }
}

/* The page a friend sees: /u/<token>. Read-only, no navigation and no workspace of its own. */
let sharedProfile = null;
async function showSharedProfile(token) {
  document.body.classList.add("shared-page");
  document.querySelectorAll(".view").forEach((el) => el.classList.add("hidden"));
  const host = document.getElementById("view-shared");
  host.classList.remove("hidden");
  document.getElementById("brand-home").addEventListener("click", () => { window.location.href = "/"; });
  try {
    sharedProfile = await api(`/api/shared/${encodeURIComponent(token)}`);
  } catch (err) {
    sharedProfile = { error: err.source || err.message };
  }
  drawSharedProfile();
}

function drawSharedProfile() {
  const host = document.getElementById("view-shared"), shared = sharedProfile;
  state.metadata = localizeMetadata(state.metadataSource);
  if (shared.error) {
    host.innerHTML = `<h1>${t("Профиль не открывается")}</h1><p class="lead section-note">${escapeHtml(tr(shared.error))}</p><p class="section-note"><a class="btn-primary" href="/">${t("На главную")}</a></p>`;
    return;
  }
  const stand = (items) => renderCabinet(groupByZone(items.map((it) => ({ ...it, tag: tagLabel(it.category), href: it.product_url }))));
  const about = shared.about && [
    lookupMetaLabel("skin_types", shared.about.skin_type, ""),
    lookupMetaLabel("hair_types", shared.about.hair_type, ""),
  ].filter(Boolean);
  document.title = `${shared.display_name || t("Полка")}. MySelfCare`;
  host.innerHTML = `
    <header class="profile-hero profile-card">
      <div class="avatar avatar-lg" aria-hidden="true">${renderAvatarInner(shared.avatar_data_url, shared.display_name)}</div>
      <div class="profile-who">
        <h1>${escapeHtml(shared.display_name || t("Полка по ссылке"))}</h1>
        ${shared.bio ? `<p class="profile-bio">${escapeHtml(shared.bio)}</p>` : ""}
        ${about?.length ? `<p class="muted">${t("Кожа и волосы: {list}", { list: escapeHtml(about.join(", ").toLowerCase()) })}</p>` : ""}
      </div>
      <a class="btn-primary" href="/">${t("Собрать свою полку")}</a>
    </header>
    ${shared.shelf?.length ? `<section class="plan-section"><h2>${t("На полке")}</h2>${stand(shared.shelf)}</section>` : ""}
    ${shared.plan?.length ? `<section class="plan-section"><h2>${t("В планах купить")}</h2>${stand(shared.plan)}</section>` : ""}
    ${!shared.shelf?.length && !shared.plan?.length ? `<p class="lead plan-section">${t("Здесь пока пусто.")}</p>` : ""}`;
}

function deleteProfileAvatar() {
  state.avatarDraft = null;
  renderIdentityUI();
  renderEditorNotes();
  document.getElementById("profile-avatar-btn").focus();
}

/* ==================== DEMO & DIAGNOSTICS MODAL ==================== */
function openDemoModal() {
  const diagInfo = document.getElementById("diag-engine-info");
  const traceHost = document.getElementById("diag-trace-list");

  if (state.routine) {
    diagInfo.textContent = t("Режим последнего подбора: {aiModeUsed} · модель: {modelUsed} · валюта: {currency}", { aiModeUsed: state.routine.ai_mode_used, modelUsed: state.routine.model_used, currency: state.currency });
    const trace = state.routine.tool_trace || [];
    traceHost.innerHTML = trace.length
      ? trace
          .map(
            (step) => `
            <div class="trace-item">
              <strong>#${step.step} ${escapeHtml(step.tool_name)}</strong> (${step.duration_ms.toFixed(1)} ms)<br/>
              ${escapeHtml(tr(step.summary))}
            </div>
          `
          )
          .join("")
      : `<p class="muted small">${t("Трассировка отсутствует.")}</p>`;
  } else {
    diagInfo.textContent = t("Рутина ещё не строилась.");
    traceHost.innerHTML = "";
  }
  diagInfo.textContent += ` · ${t("Чат: {model}", { model: state.llmModel || t("каталог") })}`;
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
    for (const entry of preset.memories || []) {
      await api("/api/memories", { method: "POST", body: JSON.stringify({ ...entry, text: t(entry.text) }) });
    }
    await api("/api/routine/generate", {
      method: "POST",
      body: JSON.stringify({ ...defaultDraft(), ...preset.profile, concerns_text: preset.profile.concerns_text && t(preset.profile.concerns_text), currency: state.currency }),
    });
    const back = (days) => { const d = new Date(); d.setDate(d.getDate() - days); return localDay(d); };
    for (const [productId, days, priceUsd] of preset.bought || []) {
      await api("/api/purchases", { method: "POST", body: JSON.stringify({ product_id: productId, price_usd: priceUsd, purchased_on: back(days), opened: true }) });
    }
    for (const [days, period] of preset.marks || []) {
      await api("/api/today/marks", { method: "PUT", body: JSON.stringify({ day: back(days), period, done: true }) });
    }
    for (const [days, tags, note] of preset.diary || []) {
      await api("/api/diary", { method: "POST", body: JSON.stringify({ day: back(days), tags, note: t(note) }) });
    }
    if (preset.city) await api("/api/workspace/city", { method: "PUT", body: JSON.stringify({ city: preset.city }) });
    closeModal("demo-modal");
    toggleProfileEditor(false);
    state.wizardOpen = false;
    await reloadWorkspace();
    loadWeather();
    switchView(preset.marks ? "today" : "routine");
    showToast(t("Демо-сценарий загружен"));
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
  modal.focus(); // the dialog itself, so no button looks pressed
}

function closeModal(id) {
  const modal = document.getElementById(id);
  const opener = dialogs.get(modal);
  dialogs.delete(modal);
  modal.classList.add("hidden");
  if (!dialogs.size) document.body.classList.remove("dialog-open");
  if (id === "photos-modal") document.getElementById("photos-body").innerHTML = ""; // no photo stays in a hidden window
  opener?.focus({ preventScroll: true });
  if (!dialogs.size) keepFocusVisible(); // the opener may have been redrawn
}

function populateCategorySelects() {
  const slotEntries = Object.entries(state.metadata.slots).sort((a, b) => a[1].order - b[1].order);
  const optionsHtml =
    `<option value="">${t("— Выберите категорию —")}</option>` +
    slotEntries
      .map(([k, meta]) => `<option value="${k}">${escapeHtml(domainLabel(meta.domain))} · ${escapeHtml(meta.label)}</option>`)
      .join("");
  document.getElementById("manual-category-select").innerHTML = optionsHtml;
  document.getElementById("edit-shelf-category").innerHTML = optionsHtml;

  document.getElementById("cat-store-filter").innerHTML =
    `<option value="">${t("Все магазины")}</option>` +
    state.metadata.stores.map((store) => `<option value="${store.id}">${escapeHtml(store.label)}</option>`).join("");

  const domSel = document.getElementById("add-catalog-domain-filter");
  const domGroup = state.metadata.domains
    .map((d) => `<option value="domain:${d.id}">${t("{label} (все)", { label: escapeHtml(d.label) })}</option>`)
    .join("");
  const slotGroup = slotEntries
    .map(([k, meta]) => `<option value="cat:${k}">${escapeHtml(meta.label)}</option>`)
    .join("");
  domSel.innerHTML =
    `<option value="">${t("Все категории")}</option>` +
    `<optgroup label="${t("По разделам")}">${domGroup}</optgroup>` +
    `<optgroup label="${t("По типу средства")}">${slotGroup}</optgroup>`;
}

async function reloadWorkspace() {
  const ws = await api("/api/workspace");
  applyWorkspaceState(ws);
  renderAll();
}

/* ==================== EVENT BINDINGS ==================== */
function bindEvents() {
  document.getElementById("topbar-user-btn").addEventListener("click", () => openAuthModal("login"));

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

  document.getElementById("start-wizard-btn").addEventListener("click", () => openWizard(1));
  document.getElementById("routine-empty-btn")?.addEventListener("click", () => openWizard(1));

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
    window.scrollTo(0, 0);
    keepFocusVisible();
  });

  document.getElementById("wiz-budget-input").addEventListener("input", (e) => {
    const value = readBudget(e.target.id);
    if (state.draft && value !== null) state.draft.budget_usd = value;
  });

  document.getElementById("wiz-concerns").addEventListener("input", (e) => { state.draft.concerns_text = e.target.value; });
  document.getElementById("wiz-open-add-modal-btn").addEventListener("click", openAddProductModal);
  document.getElementById("edit-wizard-btn").addEventListener("click", () => openWizard(1));
  document.getElementById("profile-edit-wizard-btn").addEventListener("click", () => guardProfile(() => openWizard(1)));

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
      showToast(t("Набор пересчитан под новый бюджет"));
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
      document.querySelectorAll("#routine-filter-pills .pill").forEach((b) => pressPill(b, b === btn));
      renderRoutineView();
    });
  });

  // Shelf controls
  document.getElementById("shelf-add-btn").addEventListener("click", openAddProductModal);
  document.querySelectorAll("#shelf-filter-pills .pill").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.shelfFilter = btn.dataset.sfilter;
      document.querySelectorAll("#shelf-filter-pills .pill").forEach((b) => pressPill(b, b === btn));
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
  document.getElementById("cat-audience-filter").addEventListener("change", () => loadCatalogPage(false));
  document.getElementById("cat-store-filter").addEventListener("change", () => loadCatalogPage(false));
  document.getElementById("add-catalog-domain-filter").addEventListener("change", () => loadCatalogPage(false));
  document.getElementById("cat-brand-filter").addEventListener("change", () => loadCatalogPage(false));
  document.getElementById("cat-price-filter").addEventListener("input", scheduleCatalogReload);
  document.getElementById("cat-sort-filter").addEventListener("change", () => loadCatalogPage(false));
  document.getElementById("cat-load-more-btn").addEventListener("click", () => loadCatalogPage(true));
  document.getElementById("cat-reset-filters-btn").addEventListener("click", () => {
    document.getElementById("add-search-input").value = "";
    document.getElementById("cat-direct-only").checked = false;
    document.getElementById("cat-store-filter").value = "";
    document.getElementById("add-catalog-domain-filter").value = "";
    document.getElementById("cat-brand-filter").value = "";
    document.getElementById("cat-price-filter").value = "";
    document.getElementById("cat-sort-filter").value = "default";
    loadCatalogPage(false);
  });
  document.getElementById("add-check-btn").addEventListener("click", checkTypedProduct);
  document.getElementById("manual-save-btn").addEventListener("click", saveManualShelfItem);

  // Profile Identity & Avatar Cropper bindings
  document.getElementById("profile-editor").addEventListener("submit", saveProfileIdentity);
  document.getElementById("profile-share-btn").addEventListener("click", openShareModal);
  document.getElementById("share-picture-btn").addEventListener("click", saveSharePicture);
  document.querySelectorAll("[data-share]").forEach((el) => el.addEventListener("change", () => { if (state.share) saveShare(); }));
  phoneWidth.addEventListener("change", () => { renderStartScreen(); renderRoutineView(); renderShelfView(); renderTodayView(); });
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
    const priceRaw = document.getElementById("edit-shelf-price").value;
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
          price_usd: priceRaw === "" ? null : Number(priceRaw) / (state.currency === "KZT" ? state.kztRate : 1),
          estimated_days_supply: Number(document.getElementById("edit-shelf-supply").value) || null,
          notes: document.getElementById("edit-shelf-notes").value.trim(),
        }),
      });
      closeModal("edit-shelf-modal");
      await reloadWorkspace();
      showToast(t("Данные средства обновлены"));
    } catch (err) {
      showToast(err.message);
    }
  });

  // Chat controls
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
    showToast(t("История диалога очищена"));
  });

  // Profile actions
  document.getElementById("profile-reset-btn").addEventListener("click", async () => {
    if (!confirm(t("Удалить профиль, полку, план, покупки, дневник и переписку? Вернуть их будет нельзя."))) return;
    await api("/api/workspace/reset", { method: "POST" });
    toggleProfileEditor(false);
    state.wizardOpen = false;
    await reloadWorkspace();
    switchView("home");
    showToast(t("Данные сброшены"));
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
    if (!modal) {
      if (e.key === "Escape") {
        if (typeof searchState !== "undefined" && searchState.dropdownOpen) {
          e.preventDefault();
          toggleSearchDropdown(false);
        } else if (state.chatOpen) {
          e.preventDefault();
          toggleChatDrawer(false);
        }
      }
      return;
    }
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
