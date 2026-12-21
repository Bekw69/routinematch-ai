/* Horizontal card sliders, animated header search dropdown, and database-synced Search page. */

/* ---------- Horizontal Card Slider ---------- */
function renderHorizontalSlider(cardsHtml, ariaLabel) {
  return `
    <div class="h-slider-shell">
      <button type="button" class="slider-btn slider-prev" aria-label="${t("Прокрутить влево")}" hidden>
        <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M15 6l-6 6 6 6"/></svg>
      </button>
      <div class="h-slider" role="region" aria-label="${escapeHtml(ariaLabel)}" tabindex="0">${cardsHtml}</div>
      <button type="button" class="slider-btn slider-next" aria-label="${t("Прокрутить вправо")}" hidden>
        <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M9 6l6 6-6 6"/></svg>
      </button>
    </div>`;
}

function updateSliderArrows(shell) {
  const track = shell.querySelector(".h-slider");
  const prev = shell.querySelector(".slider-prev");
  const next = shell.querySelector(".slider-next");
  if (!track || !prev || !next) return;
  const overflow = track.scrollWidth - track.clientWidth > 6;
  prev.hidden = !overflow || track.scrollLeft <= 4;
  next.hidden = !overflow || track.scrollLeft + track.clientWidth >= track.scrollWidth - 4;
}

function refreshVisibleSliders(root = document) {
  root.querySelectorAll(".h-slider-shell").forEach(updateSliderArrows);
}

const _sliderResizeObserver = typeof ResizeObserver !== "undefined"
  ? new ResizeObserver((entries) => {
      entries.forEach((entry) => {
        const shell = entry.target.closest(".h-slider-shell");
        if (shell) updateSliderArrows(shell);
      });
    })
  : null;

function bindHorizontalSliders(root = document) {
  root.querySelectorAll(".h-slider-shell").forEach((shell) => {
    const track = shell.querySelector(".h-slider");
    const prev = shell.querySelector(".slider-prev");
    const next = shell.querySelector(".slider-next");
    if (!track || shell.dataset.sliderBound) return;
    shell.dataset.sliderBound = "1";
    const step = () => {
      const card = track.firstElementChild;
      const cardWidth = card ? card.getBoundingClientRect().width + 14 : 262;
      const visibleCards = Math.max(1, Math.floor(track.clientWidth / cardWidth));
      return Math.round(visibleCards * cardWidth);
    };
    prev?.addEventListener("click", () => track.scrollBy({ left: -step(), behavior: "smooth" }));
    next?.addEventListener("click", () => track.scrollBy({ left: step(), behavior: "smooth" }));
    track.addEventListener("scroll", () => updateSliderArrows(shell), { passive: true });
    _sliderResizeObserver?.observe(track);
    requestAnimationFrame(() => updateSliderArrows(shell));
  });
  root.querySelectorAll("details").forEach((det) => {
    if (det.dataset.sliderToggleBound) return;
    det.dataset.sliderToggleBound = "1";
    det.addEventListener("toggle", () => {
      if (det.open) requestAnimationFrame(() => det.querySelectorAll(".h-slider-shell").forEach(updateSliderArrows));
    });
  });
}

window.addEventListener("resize", () => refreshVisibleSliders(), { passive: true });

/* ---------- Shared Search State (Synced with SQLite via /api/products/search) ---------- */
const searchState = {
  dropdownOpen: false,
  dropdownSeq: 0,
  pageSeq: 0,
  q: "",
  domain: "",
  category: "",
  brand: "",
  store: "",
  maxPrice: "",
  gender: "",
  sort: "default",
  directOnly: false,
  shelfOnly: false,
  offset: 0,
  limit: 24,
  items: [],
  totalCount: 0,
  hasMore: false,
  brands: [],
  domainCounts: {},
  allDomainsTotal: 0,
  syncedWithDb: false,
};

let _dropdownSearchTimer = null;
let _pageSearchTimer = null;

function searchStoreSlug(name) {
  return ({
    "Kaspi.kz": "kaspi",
    "Золотое Яблоко": "goldapple",
    "Ozon": "ozon",
    "Wildberries": "wildberries",
    "Mon Amie": "monamie",
    "MAKEUP": "makeup",
  }[name] || "default");
}

function buildSearchHashSuffix() {
  const params = new URLSearchParams();
  if (searchState.q) params.set("q", searchState.q);
  if (searchState.domain) params.set("domain", searchState.domain);
  if (searchState.category) params.set("category", searchState.category);
  if (searchState.shelfOnly) params.set("shelf", "1");
  const qs = params.toString();
  return qs ? `?${qs}` : "";
}

function syncSearchUrl() {
  if (state.activeView !== "search") return;
  const target = `#search${buildSearchHashSuffix()}`;
  if (window.location.hash !== target) {
    history.replaceState({ view: "search", index: nav.index, search: target }, "", target);
  }
}

/* ---------- Animated Header Search Dropdown ---------- */
function renderDropdownCategories() {
  const host = document.getElementById("search-dropdown-categories");
  if (!host || !state.metadata?.domains) return;
  const pills = [
    `<button type="button" class="chip" data-dd-domain="">${t("Все категории")}</button>`,
    ...state.metadata.domains.map((d) =>
      `<button type="button" class="chip" data-dd-domain="${escapeHtml(d.id)}">${escapeHtml(d.label)}</button>`
    ),
  ];
  host.innerHTML = pills.join("");
  host.querySelectorAll("[data-dd-domain]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const q = (document.getElementById("header-search-input")?.value || "").trim();
      openSearchPage({ q, domain: btn.dataset.ddDomain });
    });
  });
}

function toggleSearchDropdown(force) {
  const open = typeof force === "boolean" ? force : !searchState.dropdownOpen;
  if (open === searchState.dropdownOpen) return;
  searchState.dropdownOpen = open;

  const panel = document.getElementById("search-dropdown");
  const backdrop = document.getElementById("search-dropdown-backdrop");
  const btn = document.getElementById("header-search-btn");
  if (!panel || !backdrop || !btn) return;

  if (open) {
    if (typeof toggleChatDrawer === "function" && state.chatOpen) toggleChatDrawer(false);
    renderDropdownCategories();
    const input = document.getElementById("header-search-input");
    if (input && state.activeView === "search" && searchState.q && !input.value) {
      input.value = searchState.q;
    }
    updateDropdownClearBtn();
    panel.classList.add("open");
    panel.setAttribute("aria-hidden", "false");
    backdrop.classList.add("open");
    btn.setAttribute("aria-expanded", "true");
    btn.classList.add("active");
    requestAnimationFrame(() => input?.focus());
    fetchDropdownResults();
  } else {
    const hadFocus = panel.contains(document.activeElement);
    panel.classList.remove("open");
    panel.setAttribute("aria-hidden", "true");
    backdrop.classList.remove("open");
    btn.setAttribute("aria-expanded", "false");
    btn.classList.toggle("active", state.activeView === "search");
    if (hadFocus) btn.focus({ preventScroll: true });
  }
}

function updateDropdownClearBtn() {
  const input = document.getElementById("header-search-input");
  const clearBtn = document.getElementById("header-search-clear");
  if (clearBtn && input) clearBtn.classList.toggle("hidden", !input.value.trim());
}

function scheduleDropdownSearch() {
  updateDropdownClearBtn();
  clearTimeout(_dropdownSearchTimer);
  _dropdownSearchTimer = setTimeout(fetchDropdownResults, 160);
}

async function fetchDropdownResults() {
  const seq = ++searchState.dropdownSeq;
  const q = (document.getElementById("header-search-input")?.value || "").trim();
  const host = document.getElementById("search-dropdown-results");
  const foot = document.getElementById("search-dropdown-footer");
  if (!host || !foot) return;

  host.innerHTML = `<p class="muted small search-dd-status">${t("Ищем…")}</p>`;
  const params = new URLSearchParams({
    currency: state.currency,
    limit: "6",
    offset: "0",
    gender: currentAudience(),
  });
  if (q) params.set("q", q);

  try {
    const res = await api(`/api/products/search?${params.toString()}`);
    if (seq !== searchState.dropdownSeq) return;
    renderDropdownResults(res, q);
  } catch (err) {
    if (seq !== searchState.dropdownSeq) return;
    host.innerHTML = `<p class="muted small search-dd-status">${escapeHtml(err.message)}</p>`;
  }
}

function renderDbStatusBadges(p) {
  const badges = [];
  if (p.in_routine) badges.push(`<span class="db-badge db-badge-plan">${t("В плане")}</span>`);
  if (p.shelf_status === "using") badges.push(`<span class="db-badge db-badge-shelf">${t("На полке")}</span>`);
  else if (p.shelf_status === "wishlist") badges.push(`<span class="db-badge db-badge-wish">${t("Хочу купить")}</span>`);
  else if (p.shelf_status === "disliked") badges.push(`<span class="db-badge db-badge-warn">${t("Не подошло")}</span>`);
  if (p.source === "custom_shelf") badges.push(`<span class="db-badge">${t("Своё средство")}</span>`);
  return badges.join("");
}

function renderDropdownResults(res, q) {
  const host = document.getElementById("search-dropdown-results");
  const foot = document.getElementById("search-dropdown-footer");
  const items = res.products || [];
  const total = res.total_count || 0;

  if (!items.length) {
    host.innerHTML = `<p class="muted small search-dd-status">${t("Ничего не нашлось. Попробуйте другой запрос или сбросьте фильтры.")}</p>`;
    foot.innerHTML = `<button type="button" class="btn-secondary btn-sm" id="dd-open-all-btn">${t("Перейти к полному поиску")}</button>`;
    foot.querySelector("#dd-open-all-btn")?.addEventListener("click", () => openSearchPage({ q }));
    return;
  }

  host.innerHTML = `
    <div class="search-dd-grid">
      ${items.map((p, idx) => {
        const sub = [slotLabel(p.category), p.brand].filter(Boolean).join(" · ");
        const onShelf = p.shelf_status === "using";
        return `
          <article class="search-dd-item" style="--stagger:${idx}">
            <button type="button" class="search-dd-main" data-dd-open-product="${escapeHtml(p.id)}" data-dd-name="${escapeHtml(p.name)}" data-dd-domain="${escapeHtml(p.domain)}">
              ${renderPackTile(p, "search-dd-tile")}
              <div class="search-dd-info">
                <strong class="search-dd-name">${escapeHtml(p.name)}</strong>
                <span class="search-dd-meta">${escapeHtml(sub)}</span>
                <div class="search-dd-badges">${renderDbStatusBadges(p)}</div>
              </div>
            </button>
            <div class="search-dd-side">
              <span class="search-dd-price">${escapeHtml(p.display_price || (p.price_usd ? formatMoneyFromUsd(p.price_usd) : ""))}</span>
              ${p.source === "catalog" && !onShelf
                ? `<button type="button" class="btn-secondary btn-sm search-dd-add" data-dd-add-shelf="${escapeHtml(p.id)}">${t("На полку")}</button>`
                : ""}
            </div>
          </article>`;
      }).join("")}
    </div>`;

  host.querySelectorAll("[data-dd-open-product]").forEach((btn) => {
    btn.addEventListener("click", () => {
      openSearchPage({ q: btn.dataset.ddName, domain: btn.dataset.ddDomain });
    });
  });

  host.querySelectorAll("[data-dd-add-shelf]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      btn.disabled = true;
      await addSearchProductToShelf(btn.dataset.ddAddShelf, "using");
      fetchDropdownResults();
    });
  });

  foot.innerHTML = `
    <span class="muted small search-db-sync">${res.synced_with_db ? `<i aria-hidden="true"></i>${t("Синхронизировано с вашей полкой и планом")}` : ""}</span>
    <button type="button" class="btn-primary btn-sm" id="dd-open-all-btn">${t("Смотреть все результаты ({count})", { count: total })}</button>`;
  foot.querySelector("#dd-open-all-btn")?.addEventListener("click", () => openSearchPage({ q }));
}

/* ---------- Dedicated Search Web Page (#view-search) ---------- */
function applySearchParamsFromHash(params) {
  if (!params) return;
  searchState.q = (params.get("q") || "").trim();
  searchState.domain = (params.get("domain") || "").trim();
  searchState.category = (params.get("category") || "").trim();
  searchState.shelfOnly = params.get("shelf") === "1";
  searchState.brand = "";
  searchState.store = "";
  searchState.maxPrice = "";
  searchState.sort = "default";
  searchState.directOnly = false;
  searchState.gender = currentAudience();
  syncSearchControlsFromState();
}

function openSearchPage({ q = "", domain = "", category = "", shelfOnly = false } = {}) {
  toggleSearchDropdown(false);
  if (typeof toggleChatDrawer === "function" && state.chatOpen) toggleChatDrawer(false);

  searchState.q = String(q || "").trim();
  searchState.domain = String(domain || "").trim();
  searchState.category = String(category || "").trim();
  searchState.brand = "";
  searchState.store = "";
  searchState.maxPrice = "";
  searchState.sort = "default";
  searchState.directOnly = false;
  searchState.shelfOnly = Boolean(shelfOnly);
  searchState.gender = currentAudience();

  syncSearchControlsFromState();
  switchView("search", { hashSuffix: buildSearchHashSuffix() });
  triggerSearchPageAnimation();
  loadSearchPage(false);
}

function triggerSearchPageAnimation() {
  const sec = document.getElementById("view-search");
  if (!sec) return;
  sec.classList.remove("search-page-enter");
  void sec.offsetWidth;
  sec.classList.add("search-page-enter");
}

function populateSearchFilterSelects() {
  if (!state.metadata) return;
  const catSel = document.getElementById("search-category-filter");
  if (catSel) {
    const slots = Object.entries(state.metadata.slots || {})
      .filter(([, meta]) => !searchState.domain || meta.domain === searchState.domain)
      .sort((a, b) => a[1].order - b[1].order);
    catSel.innerHTML = `<option value="">${t("Все категории")}</option>` +
      slots.map(([id, meta]) => `<option value="${escapeHtml(id)}">${escapeHtml(meta.label)}</option>`).join("");
    catSel.value = slots.some(([id]) => id === searchState.category) ? searchState.category : "";
  }
  const storeSel = document.getElementById("search-store-filter");
  if (storeSel && state.metadata.stores) {
    const prev = searchState.store || storeSel.value;
    storeSel.innerHTML = `<option value="">${t("Все магазины")}</option>` +
      state.metadata.stores.map((s) => `<option value="${escapeHtml(s.id)}">${escapeHtml(s.label)}</option>`).join("");
    storeSel.value = prev;
  }
}

function syncSearchControlsFromState() {
  const qInput = document.getElementById("search-page-input");
  if (qInput) qInput.value = searchState.q;
  populateSearchFilterSelects();
  const storeSel = document.getElementById("search-store-filter");
  if (storeSel) storeSel.value = searchState.store;
  const sortSel = document.getElementById("search-sort-filter");
  if (sortSel) sortSel.value = searchState.sort;
  const priceInput = document.getElementById("search-price-filter");
  if (priceInput) priceInput.value = searchState.maxPrice;
  const audSel = document.getElementById("search-audience-filter");
  if (audSel) audSel.value = searchState.gender || currentAudience();
  const dirCb = document.getElementById("search-direct-only");
  if (dirCb) dirCb.checked = searchState.directOnly;
  const shelfCb = document.getElementById("search-shelf-only");
  if (shelfCb) shelfCb.checked = searchState.shelfOnly;
}

function renderSearchDomainChips() {
  const host = document.getElementById("search-domain-chips");
  if (!host || !state.metadata?.domains) return;
  const counts = searchState.domainCounts || {};
  const allTotal = searchState.allDomainsTotal || 0;
  const allActive = !searchState.domain;
  const chips = [
    `<button type="button" class="chip ${allActive ? "selected" : ""}" aria-pressed="${allActive}" data-sp-domain="">${t("Все")}${allTotal ? ` · ${allTotal}` : ""}</button>`,
    ...state.metadata.domains.map((d) => {
      const active = searchState.domain === d.id;
      const cnt = counts[d.id];
      return `<button type="button" class="chip ${active ? "selected" : ""}" aria-pressed="${active}" data-sp-domain="${escapeHtml(d.id)}">${escapeHtml(d.label)}${cnt ? ` · ${cnt}` : ""}</button>`;
    }),
  ];
  host.innerHTML = chips.join("");
  host.querySelectorAll("[data-sp-domain]").forEach((btn) => {
    btn.addEventListener("click", () => {
      searchState.domain = btn.dataset.spDomain;
      searchState.category = "";
      searchState.brand = "";
      populateSearchFilterSelects();
      syncSearchUrl();
      loadSearchPage(false);
    });
  });
}

function scheduleSearchPageReload() {
  clearTimeout(_pageSearchTimer);
  _pageSearchTimer = setTimeout(() => {
    syncSearchUrl();
    loadSearchPage(false);
  }, 180);
}

async function loadSearchPage(append = false) {
  const seq = ++searchState.pageSeq;
  searchState.q = (document.getElementById("search-page-input")?.value || "").trim();
  searchState.category = document.getElementById("search-category-filter")?.value || "";
  searchState.store = document.getElementById("search-store-filter")?.value || "";
  searchState.brand = document.getElementById("search-brand-filter")?.value || "";
  searchState.maxPrice = (document.getElementById("search-price-filter")?.value || "").trim();
  searchState.sort = document.getElementById("search-sort-filter")?.value || "default";
  searchState.gender = document.getElementById("search-audience-filter")?.value || currentAudience();
  searchState.directOnly = Boolean(document.getElementById("search-direct-only")?.checked);
  searchState.shelfOnly = Boolean(document.getElementById("search-shelf-only")?.checked);

  if (!append) {
    searchState.offset = 0;
    searchState.items = [];
  }

  const params = new URLSearchParams({
    currency: state.currency,
    limit: String(searchState.limit),
    offset: String(searchState.offset),
    gender: searchState.gender,
  });
  if (searchState.q) params.set("q", searchState.q);
  if (searchState.domain) params.set("domain", searchState.domain);
  if (searchState.category) params.set("category", searchState.category);
  if (searchState.brand) params.set("brand", searchState.brand);
  if (searchState.store) params.set("store", searchState.store);
  if (searchState.sort && searchState.sort !== "default") params.set("sort", searchState.sort);
  if (searchState.directOnly) params.set("direct_only", "true");
  if (searchState.shelfOnly) params.set("shelf_only", "true");
  if (searchState.maxPrice !== "" && Number(searchState.maxPrice) >= 0) {
    params.set("max_price_display", String(Number(searchState.maxPrice)));
  }

  const grid = document.getElementById("search-results-grid");
  const loadMoreBtn = document.getElementById("search-load-more-btn");
  if (!append && grid) {
    grid.innerHTML = `<p class="muted">${t("Ищем…")}</p>`;
  } else if (loadMoreBtn) {
    loadMoreBtn.disabled = true;
    loadMoreBtn.textContent = t("Загружаем...");
  }

  try {
    const res = await api(`/api/products/search?${params.toString()}`);
    if (seq !== searchState.pageSeq) return;
    searchState.totalCount = res.total_count ?? res.count ?? 0;
    searchState.hasMore = Boolean(res.has_more);
    searchState.brands = res.brands || [];
    searchState.domainCounts = res.domain_counts || {};
    searchState.allDomainsTotal = res.all_domains_total ?? searchState.totalCount;
    searchState.syncedWithDb = Boolean(res.synced_with_db);
    const nextItems = res.products || [];
    searchState.items = append ? searchState.items.concat(nextItems) : nextItems;
    searchState.offset = searchState.items.length;

    syncSearchBrandOptions();
    renderSearchDomainChips();
    renderSearchResults(append ? nextItems.length : 0);
  } catch (err) {
    if (seq !== searchState.pageSeq) return;
    if (grid) grid.innerHTML = `<div class="alert alert-danger">${escapeHtml(err.message)}</div>`;
  } finally {
    if (loadMoreBtn) loadMoreBtn.disabled = false;
  }
}

function syncSearchBrandOptions() {
  const sel = document.getElementById("search-brand-filter");
  if (!sel) return;
  const opts = [`<option value="">${t("Все бренды")}</option>`]
    .concat(searchState.brands.map((b) => `<option value="${escapeHtml(b)}">${escapeHtml(b)}</option>`))
    .join("");
  sel.innerHTML = opts;
  sel.value = searchState.brand && searchState.brands.includes(searchState.brand) ? searchState.brand : "";
}

function renderSearchResults() {
  const grid = document.getElementById("search-results-grid");
  const countEl = document.getElementById("search-results-count");
  const syncEl = document.getElementById("search-db-status");
  const resetBtn = document.getElementById("search-reset-btn");
  const loadMoreBtn = document.getElementById("search-load-more-btn");
  if (!grid) return;

  const hasFilters = Boolean(
    searchState.q || searchState.domain || searchState.category || searchState.brand ||
    searchState.store || searchState.maxPrice !== "" || searchState.sort !== "default" ||
    searchState.directOnly || searchState.shelfOnly
  );
  resetBtn?.classList.toggle("hidden", !hasFilters);

  if (countEl) {
    const activeDom = searchState.domain ? `${domainLabel(searchState.domain)} · ` : "";
    countEl.textContent = searchState.totalCount > 0
      ? `${activeDom}${t("{count} {count|товар|товара|товаров}", { count: searchState.totalCount })}`
      : "";
  }
  if (syncEl) {
    syncEl.innerHTML = searchState.syncedWithDb
      ? `<i aria-hidden="true"></i>${t("Синхронизировано с вашей полкой и планом")}`
      : "";
  }

  if (!searchState.items.length) {
    grid.innerHTML = `<p class="muted">${t("Ничего не нашлось. Попробуйте другой запрос или сбросьте фильтры.")}</p>`;
    loadMoreBtn?.classList.add("hidden");
    return;
  }

  grid.innerHTML = searchState.items.map((p, idx) => {
    const variant = renderVariantLine(p).split(", ")[0];
    const metaLine = [
      slotLabel(p.category),
      variant,
      p.gender_focus && p.gender_focus !== "unisex" ? t(FOCUS_LABELS[p.gender_focus]).toLowerCase() : "",
    ].filter(Boolean).join(" · ");
    const ratingText = p.rating ? `★ ${Number(p.rating).toFixed(1)}` : "";
    const storeLabel = p.store_name || "";
    const onShelf = p.shelf_status === "using";
    const onWish = p.shelf_status === "wishlist";
    const warn = p.blocked_reason || blockReason(p.id);
    const badges = renderDbStatusBadges(p);
    return `
      <article class="catalog-card search-result-card" style="--stagger:${Math.min(idx, 12)}">
        <div class="catalog-art tone-${escapeHtml(p.domain)}">
          ${storeLabel ? `<span class="store-badge store-${searchStoreSlug(storeLabel)}" translate="no"><i aria-hidden="true"></i>${escapeHtml(storeLabel)}</span>` : ""}
          ${ratingText ? `<span class="rating-badge" aria-hidden="true">${escapeHtml(ratingText)}</span>` : ""}
          ${renderPack(p)}
        </div>
        <div class="catalog-card-body">
          ${p.brand ? `<div class="catalog-card-brand" translate="no">${escapeHtml(p.brand)}</div>` : ""}
          <div class="catalog-card-title">${p.product_url
            ? `<a href="${escapeHtml(p.product_url)}" target="_blank" rel="noopener noreferrer" title="${t("Открыть в магазине")}">${escapeHtml(p.name)}</a>`
            : escapeHtml(p.name)}</div>
          <div class="catalog-card-meta">${escapeHtml(metaLine)}${warn ? `<br /><span class="danger-text">${t("Вам не подходит: {list}", { list: escapeHtml(warn) })}</span>` : ""}</div>
          ${badges ? `<div class="search-card-badges">${badges}</div>` : ""}
          <div class="catalog-card-actions">
            <span class="item-price">${escapeHtml(p.display_price || (p.price_usd ? formatMoneyFromUsd(p.price_usd) : ""))}</span>
            <div class="search-card-btns">
              ${p.source === "catalog" && !onShelf && !onWish
                ? `<button type="button" class="btn-ghost catalog-add-btn" data-sp-wish="${escapeHtml(p.id)}" title="${t("Хочу купить")}">${t("Хочу купить")}</button>`
                : ""}
              ${p.source === "catalog"
                ? (onShelf
                  ? `<span class="catalog-on-shelf">${t("На полке")}</span>`
                  : `<button type="button" class="btn-secondary catalog-add-btn" data-sp-add="${escapeHtml(p.id)}">${t("На полку")}</button>`)
                : `<span class="catalog-on-shelf">${t("На полке")}</span>`}
            </div>
          </div>
        </div>
      </article>`;
  }).join("");

  grid.querySelectorAll("[data-sp-add]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      btn.disabled = true;
      await addSearchProductToShelf(btn.dataset.spAdd, "using");
    });
  });
  grid.querySelectorAll("[data-sp-wish]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      btn.disabled = true;
      await addSearchProductToShelf(btn.dataset.spWish, "wishlist");
    });
  });

  if (loadMoreBtn) {
    loadMoreBtn.textContent = t("Показать ещё");
    loadMoreBtn.classList.toggle("hidden", !searchState.hasMore);
  }
}

async function addSearchProductToShelf(productId, status = "using") {
  try {
    await api("/api/shelf", {
      method: "POST",
      body: JSON.stringify({ product_id: productId, status, in_active_routine: status === "using" }),
    });
    await reloadWorkspace();
    showToast(status === "wishlist" ? t("Добавлено в «Хочу купить»") : t("Добавлено на «Мою полку»"));
  } catch (err) {
    showToast(err.message);
  }
}

function refreshSearchIfActive() {
  if (state.activeView === "search") {
    populateSearchFilterSelects();
    loadSearchPage(false);
  }
  if (searchState.dropdownOpen) {
    renderDropdownCategories();
    fetchDropdownResults();
  }
}

function bindSearchEvents() {
  document.getElementById("header-search-btn")?.addEventListener("click", () => toggleSearchDropdown());
  document.getElementById("search-dropdown-backdrop")?.addEventListener("click", () => toggleSearchDropdown(false));
  document.getElementById("header-search-close")?.addEventListener("click", () => toggleSearchDropdown(false));
  document.getElementById("header-search-clear")?.addEventListener("click", () => {
    const input = document.getElementById("header-search-input");
    if (input) {
      input.value = "";
      input.focus();
    }
    scheduleDropdownSearch();
  });
  document.getElementById("header-search-input")?.addEventListener("input", scheduleDropdownSearch);
  document.getElementById("header-search-form")?.addEventListener("submit", (e) => {
    e.preventDefault();
    const q = (document.getElementById("header-search-input")?.value || "").trim();
    openSearchPage({ q });
  });

  // Dedicated search page controls
  document.getElementById("search-page-form")?.addEventListener("submit", (e) => {
    e.preventDefault();
    syncSearchUrl();
    loadSearchPage(false);
  });
  document.getElementById("search-page-input")?.addEventListener("input", scheduleSearchPageReload);
  ["search-category-filter", "search-store-filter", "search-brand-filter", "search-sort-filter", "search-audience-filter"].forEach((id) => {
    document.getElementById(id)?.addEventListener("change", () => {
      syncSearchUrl();
      loadSearchPage(false);
    });
  });
  document.getElementById("search-price-filter")?.addEventListener("input", scheduleSearchPageReload);
  document.getElementById("search-direct-only")?.addEventListener("change", () => loadSearchPage(false));
  document.getElementById("search-shelf-only")?.addEventListener("change", () => {
    syncSearchUrl();
    loadSearchPage(false);
  });
  document.getElementById("search-load-more-btn")?.addEventListener("click", () => loadSearchPage(true));
  document.getElementById("search-reset-btn")?.addEventListener("click", () => {
    searchState.q = "";
    searchState.domain = "";
    searchState.category = "";
    searchState.brand = "";
    searchState.store = "";
    searchState.maxPrice = "";
    searchState.sort = "default";
    searchState.directOnly = false;
    searchState.shelfOnly = false;
    searchState.gender = currentAudience();
    syncSearchControlsFromState();
    syncSearchUrl();
    loadSearchPage(false);
  });

  // Quick keyboard shortcut "/" or Ctrl+K to open search dropdown
  document.addEventListener("keydown", (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
      e.preventDefault();
      toggleSearchDropdown(true);
    }
  });
}
