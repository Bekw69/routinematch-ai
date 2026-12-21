/* Profile and settings, and the language and theme switches of the header. */

/* ---------- Language and theme ---------- */
const THEME_NAMES = { system: msg("Как в системе"), light: msg("Светлая"), dark: msg("Тёмная") };

function renderPreferences() {
  const [, short, full] = LANGUAGES.find(([id]) => id === prefs.lang);
  const languageButton = document.getElementById("lang-btn");
  languageButton.querySelector("span").textContent = short;
  languageButton.setAttribute("aria-label", t("Язык: {language}", { language: full }));
  document.getElementById("lang-menu").innerHTML = LANGUAGES.map(([id, , name]) =>
    `<button type="button" role="menuitemradio" lang="${id}" tabindex="-1" aria-checked="${id === prefs.lang}" data-lang="${id}">${name}</button>`).join("");
  document.getElementById("lang-menu").setAttribute("aria-label", t("Язык"));

  const themeButton = document.getElementById("theme-btn");
  const label = isDark() ? t("Включить светлую тему") : t("Включить тёмную тему");
  themeButton.setAttribute("aria-label", label);
  themeButton.title = label;

  renderSegment(document.getElementById("profile-language"), LANGUAGES.map(([id, , name]) => [id, name]), prefs.lang, setLanguage);
  renderSegment(document.getElementById("profile-theme"), THEMES.map((id) => [id, t(THEME_NAMES[id])]), prefs.theme, setTheme);
}

/* One choice out of a few short ones. */
function renderSegment(host, options, selected, onChange) {
  host.innerHTML = options.map(([id, name]) =>
    `<button type="button" aria-pressed="${id === selected}" data-option="${id}">${escapeHtml(name)}</button>`).join("");
  host.querySelectorAll("button").forEach((btn) => btn.addEventListener("click", async () => {
    if (btn.getAttribute("aria-pressed") === "true") return;
    await onChange(btn.dataset.option);
    host.querySelector(`[data-option="${btn.dataset.option}"]`)?.focus({ preventScroll: true });
  }));
}

function setTheme(theme) {
  savePref("theme", theme);
  applyTheme();
  renderPreferences();
}

async function setLanguage(lang) {
  if (lang === prefs.lang) return;
  try {
    await loadLanguage(lang);
  } catch {
    return showToast(t("Не удалось загрузить язык. Проверьте подключение."));
  }
  savePref("lang", lang);
  drawStaticPhrases();
  redrawInLanguage();
}

/* Everything on the screen again. What the user is typing stays in the fields. */
function redrawInLanguage() {
  renderPreferences();
  if (sharedProfile) return drawSharedProfile();
  if (!state.metadataSource) return;
  state.metadata = localizeMetadata(state.metadataSource);
  state.fxDisclosure = state.metadata.currency?.disclosure || "";
  document.getElementById("fx-note").textContent = catalogPriceNote();
  document.querySelectorAll("[data-price-note]").forEach((el) => { el.textContent = catalogPriceNote(); });
  populateCategorySelects();
  populateSearchFilterSelects();
  updateCurrencyUI();
  renderEditorNotes();
  document.title = sectionTitle(state.activeView);
  renderAll();
  loadWeather();
}

function toggleLanguageMenu(open) {
  const button = document.getElementById("lang-btn"), menu = document.getElementById("lang-menu");
  menu.classList.toggle("hidden", !open);
  button.setAttribute("aria-expanded", String(open));
  if (open) menu.querySelector("[aria-checked=true]").focus();
}

function bindPreferences() {
  const button = document.getElementById("lang-btn"), menu = document.getElementById("lang-menu");
  renderPreferences();
  bindSelfie();
  document.querySelectorAll("[data-pick]").forEach((btn) => btn.addEventListener("click", () => document.getElementById(btn.dataset.pick).click()));
  document.getElementById("phototype-btn").addEventListener("click", () => openSelfie(savePhototype));
  document.getElementById("phototype-clear-btn").addEventListener("click", () => savePhototype({
    skin_tone: null, sun_reaction: null, phototype: null, phototype_source: null,
  }));
  document.getElementById("profile-shelf").addEventListener("click", () => guardProfile(() => switchView("shelf")));
  document.getElementById("theme-btn").addEventListener("click", () => setTheme(isDark() ? "light" : "dark"));
  document.addEventListener("themechange", renderPreferences);
  button.addEventListener("click", () => toggleLanguageMenu(menu.classList.contains("hidden")));
  button.addEventListener("keydown", (event) => {
    if (event.key !== "ArrowDown") return;
    event.preventDefault();
    toggleLanguageMenu(true);
  });
  menu.addEventListener("click", async (event) => {
    const item = event.target.closest("[data-lang]");
    if (!item) return;
    toggleLanguageMenu(false);
    button.focus();
    await setLanguage(item.dataset.lang);
  });
  menu.addEventListener("keydown", (event) => {
    const items = [...menu.children], at = items.indexOf(document.activeElement);
    const next = { ArrowDown: (at + 1) % items.length, ArrowUp: (at + items.length - 1) % items.length, Home: 0, End: items.length - 1 }[event.key];
    if (next !== undefined) {
      event.preventDefault();
      items[next].focus();
    } else if (event.key === "Escape" || event.key === "Tab") {
      toggleLanguageMenu(false);
      if (event.key === "Escape") button.focus();
    }
  });
  document.addEventListener("pointerdown", (event) => {
    if (!event.target.closest(".lang-switch")) toggleLanguageMenu(false);
  });
}

/* ---------- Profile head ---------- */
function renderIdentityUI() {
  document.getElementById("topbar-user-btn").classList.toggle("hidden", Boolean(state.account));
  const photo = state.avatarDraft !== undefined ? state.avatarDraft : state.avatarDataUrl;
  const topAvatar = document.getElementById("topbar-profile-avatar");
  const topIcon = document.getElementById("topbar-profile-icon");
  if (topAvatar && topIcon) {
    const showAvatar = Boolean(state.account);
    topAvatar.classList.toggle("hidden", !showAvatar);
    topIcon.classList.toggle("hidden", showAvatar);
    if (showAvatar) topAvatar.innerHTML = renderAvatarInner(photo, state.displayName);
  }
  const editing = !document.getElementById("profile-editor").classList.contains("hidden");
  document.getElementById("profile-avatar-preview").innerHTML = renderAvatarInner(photo, state.displayName);
  document.getElementById("profile-avatar-btn").setAttribute("aria-label", photo ? t("Заменить фото") : t("Загрузить фото"));
  document.getElementById("avatar-delete-btn").classList.toggle("hidden", !(editing && photo));
  document.getElementById("profile-title").textContent = state.displayName || t("Профиль");
  const bio = document.getElementById("profile-bio");
  bio.textContent = state.bio;
  bio.classList.toggle("hidden", !state.bio);
  const using = state.shelf.filter((it) => it.status === "using");
  const toBuy = (state.routine?.steps || []).filter((s) => s.status === "recommended").length;
  document.getElementById("profile-counts").textContent = [
    using.length ? t("На полке {n} {n|средство|средства|средств}", { n: using.length }) : "",
    toBuy ? t("В плане покупок {n}", { n: toBuy }) : "",
  ].filter(Boolean).join(" · ");
  renderProfileShelf(using);
}

/* A short plank with the user's own products, the same wood as the shelf. It opens the shelf. */
function renderProfileShelf(using) {
  const host = document.getElementById("profile-shelf");
  const items = [...using].sort((a, b) => ZONE_ORDER.indexOf(a.domain) - ZONE_ORDER.indexOf(b.domain)).slice(0, 5);
  host.classList.toggle("hidden", !items.length);
  host.style.setProperty("--columns", Math.max(items.length, 3));
  host.innerHTML = `<span class="board">${items.map((it) =>
    `<span class="standing" style="--h:${standingHeight(it).toFixed(2)}"><span class="stand">${renderStandingPicture(it)}</span></span>`).join("")}</span>`;
}

/* ---------- Settings ---------- */
const AUDIENCE_SHORT = { female: msg("Женские"), male: msg("Мужские"), unspecified: msg("Все") };

function renderProfileView() {
  renderIdentityUI();
  renderAccountCard();
  renderMemories();
  renderPreferences();
  const audience = document.getElementById("profile-audience");
  renderSegment(audience, AUDIENCES.map(([id]) => [id, t(AUDIENCE_SHORT[id])]), currentAudience(), saveAudience);
  audience.closest(".set-row").classList.toggle("hidden", !state.profile && !state.account);
  const known = state.profile?.phototype;
  document.getElementById("phototype-row").classList.toggle("hidden", !state.profile);
  document.getElementById("set-phototype-hint").textContent = known
    ? phototypeText(state.profile) + (state.profile.phototype_source === "photo" ? ` · ${t("по фото, без ответа")}` : "")
    : t("По селфи и одному вопросу. Фото не покидает это устройство.");
  document.getElementById("phototype-btn").textContent = known ? t("Изменить") : t("Определить по селфи");
  document.getElementById("phototype-clear-btn").classList.toggle("hidden", !known);
  renderPriceTier(document.getElementById("profile-tier"), document.getElementById("set-tier-hint"), state.profile?.price_tier, savePriceTier);
  document.getElementById("profile-tier").closest(".set-row").classList.toggle("hidden", !state.profile);
  const stores = document.getElementById("profile-stores");
  renderStoreChips(stores, state.profile?.stores, saveStores);
  stores.closest(".set-row").classList.toggle("hidden", !state.profile);
  document.getElementById("profile-edit-wizard-btn").textContent = state.profile ? t("Изменить") : t("Заполнить");
  renderAnswers(document.getElementById("profile-summary-body"), state.profile, true);
}

/* Economy, balanced, premium. The hint under it says what the choice changes. */
function renderPriceTier(host, hint, selected = "balanced", onChange) {
  const tiers = state.metadata?.price_tiers || [];
  renderSegment(host, tiers.map((tier) => [tier.id, tier.label]), selected || "balanced", onChange);
  hint.textContent = tiers.find((tier) => tier.id === (selected || "balanced"))?.hint || "";
}

async function savePhototype(fields) {
  try {
    const ws = await api("/api/workspace/phototype", { method: "PUT", body: JSON.stringify(fields) });
    applyWorkspaceState(ws);
    renderAll();
    showToast(fields.phototype ? t("Сохранено: {text}", { text: phototypeText(fields) }) : t("Фототип удалён"));
  } catch (err) {
    showToast(err.message);
  }
}

async function savePriceTier(tier) {
  try {
    const hadPlan = Boolean(state.routine);
    const ws = await api("/api/workspace/price-tier", { method: "PUT", body: JSON.stringify({ price_tier: tier }) });
    applyWorkspaceState(ws);
    renderAll();
    const name = state.metadata.price_tiers.find((item) => item.id === tier).label.toLowerCase();
    showToast(hadPlan ? t("План собран заново, уровень цен: {tier}", { tier: name }) : t("Сохранено"));
  } catch (err) {
    showToast(err.message);
  }
}

/* Short answers are cells, lists are tags, the user's own words are a text. Unanswered questions are left out. */
/* Answers open the questionnaire on the step where they are asked. The shared page shows them as text. */
function renderAnswers(host, p, editable = false) {
  if (!p) {
    host.innerHTML = `<p class="muted">${t("Анкета ещё не заполнена. Ответьте на несколько вопросов, и мы соберём план.")}</p>`;
    return;
  }
  const label = (list, id) => (!id || id === "unknown" || id === "unspecified" ? "" : lookupMetaLabel(list, id, ""));
  const cells = [
    [t("Бюджет"), formatMoneyFromUsd(p.budget_usd), 4],
    [t("Сложность"), label("complexities", p.routine_complexity), 4],
    [t("Уровень цен"), label("price_tiers", p.price_tier || "balanced"), 4],
    [t("Тип кожи"), label("skin_types", p.skin_type), 2],
    [t("Волосы"), label("hair_types", p.hair_type), 2],
    [t("Бритьё"), label("shaving_habits", p.shaving_habit), 2],
    [t("Борода"), p.gender === "female" ? "" : label("beard_options", p.has_beard), 2],
    [t("Макияж"), label("makeup_usage_options", p.uses_makeup), 2],
  ].filter(([, value]) => value);
  const change = (name, step) => (editable
    ? `<button type="button" class="answer-edit" data-wizard-step="${step}" aria-label="${escapeHtml(t("Изменить: {name}", { name }))}">${t("Изменить")}</button>` : "");
  const tags = (title, values, step) => values.length
    ? `<div class="answer-list"><div class="answer-head"><h4>${title}</h4>${change(title, step)}</div><ul class="tags">${values.map((v) => `<li>${escapeHtml(v)}</li>`).join("")}</ul></div>` : "";
  const goals = ["skincare", "haircare", "bodycare", "hands_lips", "oral", "nails", "grooming", "makeup"]
    .flatMap((domain) => ((p.domains || []).includes(domain) ? p[`${domain}_goals`] || [] : []).map((id) => label(`${domain}_goals`, id)))
    .filter(Boolean);
  host.innerHTML = `
    <${editable ? "div" : "dl"} class="answer-cells">${cells.map(([name, value, step]) => editable
      ? `<button type="button" class="answer-cell" data-wizard-step="${step}" title="${escapeHtml(t("Изменить: {name}", { name }))}"><span class="cell-name">${name}</span><span class="cell-value">${escapeHtml(value)}</span></button>`
      : `<div><dt>${name}</dt><dd>${escapeHtml(value)}</dd></div>`).join("")}</${editable ? "div" : "dl"}>
    ${tags(t("Категории"), (p.domains || []).map(domainLabel), 1)}
    ${tags(t("Задачи"), [...new Set(goals)], 2)}
    ${tags(t("Чего не должно быть"), (p.avoidances || []).map((id) => label("avoidances", id)), 2)}
    ${renderWishes(p.concerns_text || "", editable ? change(t("Пожелания"), 2) : "")}`;
  host.querySelectorAll("[data-wizard-step]").forEach((btn) => btn.addEventListener("click",
    () => guardProfile(() => openWizard(Number(btn.dataset.wizardStep)))));
}

// Wishes grow with every request to the assistant, so a long text is split and folded.
function renderWishes(text, change = "") {
  const wishes = text.split(/;\s+|\n+/).map((part) => part.trim()).filter(Boolean);
  if (!wishes.length) return "";
  const list = (items) => items.map((wish) => `<p>${escapeHtml(capitalize(wish))}</p>`).join("");
  return `
    <div class="answer-list wishes"><div class="answer-head"><h4>${t("Пожелания")}</h4>${change}</div>
      ${list(wishes.slice(0, 2))}
      ${wishes.length > 2 ? `<details class="fold"><summary>${t("Показать ещё {n}", { n: wishes.length - 2 })}</summary>${list(wishes.slice(2))}</details>` : ""}
    </div>`;
}

function renderAccountCard() {
  const card = document.getElementById("profile-account-card");
  if (!state.account) {
    card.innerHTML = `
      <div class="set-row">
        <div class="set-name"><h3>${t("Вы не вошли")}</h3><p>${t("Сейчас план привязан к этому браузеру. С аккаунтом он откроется и на другом устройстве.")}</p></div>
        <div class="set-control"><button type="button" id="profile-open-login-btn" class="btn-secondary">${t("Войти")}</button></div>
      </div>`;
    card.querySelector("#profile-open-login-btn").addEventListener("click", () => openAuthModal("login"));
    return;
  }
  card.innerHTML = `
    <div class="set-row">
      <div class="set-name"><h3>${escapeHtml(state.account.login)}</h3><p>${t("Вы вошли в аккаунт на этом устройстве.")}</p></div>
      <div class="set-control"><button type="button" id="profile-logout-btn" class="btn-secondary">${t("Выйти")}</button></div>
    </div>
    <details class="set-row set-details">
      <summary><span class="set-name"><span class="set-title">${t("Пароль")}</span><span>${t("После смены нужно войти заново на всех устройствах.")}</span></span><span class="btn-ghost" aria-hidden="true">${t("Сменить")}</span></summary>
      <form id="password-change" class="password-form">
        <label><span>${t("Текущий пароль")}</span><input name="current" type="password" autocomplete="current-password" required maxlength="128"></label>
        <label><span>${t("Новый пароль (от 6 символов)")}</span><input name="next" type="password" autocomplete="new-password" required minlength="6" maxlength="128"></label>
        <label><span>${t("Повторите новый пароль")}</span><input name="repeat" type="password" autocomplete="new-password" required maxlength="128"></label>
        <span role="alert"></span>
        <button class="btn-primary" type="submit">${t("Сохранить и выйти на всех устройствах")}</button>
      </form>
    </details>`;

  card.querySelector("#password-change").addEventListener("submit", changePassword);
  card.querySelector("#profile-logout-btn").addEventListener("click", () => guardProfile(logoutAccount));
}

async function changePassword(event) {
  event.preventDefault();
  const form = event.currentTarget;
  const { current, next, repeat } = form.elements;
  const error = form.querySelector("[role=alert]");
  if (next.value !== repeat.value) {
    error.textContent = t("Пароли не совпадают.");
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
}
