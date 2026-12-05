/* RoutineMatch AI — Interactive Frontend Application */

const KZT_RATE = 500;

const state = {
  currency: "USD",
  metadata: null,
  catalog: [],
  domains: ["skincare", "haircare"],
  skinType: "combination",
  hairType: "wavy",
  hairTraits: [],
  skincareGoals: ["hydration", "oil_control"],
  haircareGoals: ["scalp_health", "frizz_control"],
  avoidances: [],
  ownedProducts: [], // { product_id?, custom_name?, preview }
  lastProfile: null,
  lastResponse: null,
  rebalanceTimer: null,
};

const PRESETS = {
  student_acne: {
    domains: ["skincare", "haircare"],
    skinType: "acne_prone",
    hairType: "straight",
    hairTraits: ["oily_scalp", "fine"],
    skincareGoals: ["acne_control", "oil_control", "pore_refining"],
    haircareGoals: ["dandruff_control", "scalp_health", "volume"],
    avoidances: [],
    concerns: "Breakouts on chin, shiny forehead, itchy flaky scalp on a student budget.",
    budget: 45,
    owned: [],
  },
  retinol_owner: {
    domains: ["skincare", "haircare"],
    skinType: "dry",
    hairType: "wavy",
    hairTraits: ["damaged"],
    skincareGoals: ["anti_aging", "hydration", "barrier_repair", "brightening"],
    haircareGoals: ["damage_repair", "frizz_control"],
    avoidances: ["fragrance_sensitive"],
    concerns: "Dryness around cheeks, want anti-aging without irritation since I already use retinol.",
    budget: 65,
    owned: [
      { custom_name: "CeraVe Resurfacing Retinol Serum" },
      { custom_name: "CeraVe Hydrating Facial Cleanser" },
    ],
  },
  sensitive_curls: {
    domains: ["skincare", "haircare"],
    skinType: "sensitive",
    hairType: "curly",
    hairTraits: ["color_treated", "damaged", "dry_scalp"],
    skincareGoals: ["soothing", "barrier_repair", "hydration"],
    haircareGoals: ["curl_definition", "damage_repair", "frizz_control"],
    avoidances: ["fragrance_sensitive", "sulfate_sensitive"],
    concerns: "Red flaky patches near nose and bleached snapping curls that frizz in humidity.",
    budget: 95,
    owned: [],
  },
};

function formatMoney(usd) {
  if (usd == null || Number.isNaN(usd)) return "$0";
  if (state.currency === "KZT") {
    const kzt = Math.round(usd * KZT_RATE);
    return `${kzt.toLocaleString("en-US")} ₸`;
  }
  return `$${Number(usd).toFixed(usd % 1 === 0 ? 0 : 2)}`;
}

function prettyLabel(key) {
  return String(key || "")
    .replace(/_/g, " ")
    .replace(/\b\w/g, (c) => c.toUpperCase());
}

async function init() {
  const [healthRes, metaRes, catRes] = await Promise.all([
    fetch("/api/health").then((r) => r.json()),
    fetch("/api/metadata").then((r) => r.json()),
    fetch("/api/catalog").then((r) => r.json()),
  ]);

  state.metadata = metaRes;
  state.catalog = catRes.products || [];

  const statusPill = document.getElementById("engine-status-pill");
  statusPill.textContent = healthRes.llm_configured
    ? `${healthRes.catalog_size} products · LLM Agent Ready`
    : `${healthRes.catalog_size} products · Local RAG + MCKP`;

  populateCatalogSelect();
  renderFormChips();
  renderCatalogGrid();
  bindEvents();
  updateBudgetHint();
}

function populateCatalogSelect() {
  const sel = document.getElementById("catalog-owned-select");
  sel.innerHTML = `<option value="">Pick from ${state.catalog.length} catalog products...</option>`;
  const sorted = [...state.catalog].sort((a, b) => a.domain.localeCompare(b.domain) || a.name.localeCompare(b.name));
  for (const p of sorted) {
    const opt = document.createElement("option");
    opt.value = p.id;
    opt.textContent = `[${p.domain === "skincare" ? "Skin" : "Hair"}] ${p.name} ($${p.price_usd})`;
    sel.appendChild(opt);
  }
}

function renderChipGroup(containerId, items, isSelectedFn, onToggle, extraClass = "") {
  const container = document.getElementById(containerId);
  container.innerHTML = "";
  for (const item of items) {
    const id = typeof item === "string" ? item : item.id;
    const label = typeof item === "string" ? prettyLabel(item) : item.label;
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = `chip ${extraClass} ${isSelectedFn(id) ? "selected" : ""}`;
    btn.textContent = label;
    btn.addEventListener("click", () => {
      onToggle(id);
      renderFormChips();
    });
    container.appendChild(btn);
  }
}

function toggleArrayItem(arr, val) {
  const idx = arr.indexOf(val);
  if (idx >= 0) arr.splice(idx, 1);
  else arr.push(val);
}

function renderFormChips() {
  if (!state.metadata) return;
  const m = state.metadata;

  document.getElementById("skincare-section").classList.toggle("hidden", !state.domains.includes("skincare"));
  document.getElementById("haircare-section").classList.toggle("hidden", !state.domains.includes("haircare"));

  renderChipGroup("skin-type-chips", m.skin_types, (id) => state.skinType === id, (id) => {
    state.skinType = id;
  });
  renderChipGroup("skincare-goals-chips", m.skincare_goals, (id) => state.skincareGoals.includes(id), (id) => {
    toggleArrayItem(state.skincareGoals, id);
  });
  renderChipGroup("hair-type-chips", m.hair_types, (id) => state.hairType === id, (id) => {
    state.hairType = id;
  });
  renderChipGroup("hair-traits-chips", m.hair_traits, (id) => state.hairTraits.includes(id), (id) => {
    toggleArrayItem(state.hairTraits, id);
  });
  renderChipGroup("haircare-goals-chips", m.haircare_goals, (id) => state.haircareGoals.includes(id), (id) => {
    toggleArrayItem(state.haircareGoals, id);
  });
  renderChipGroup(
    "avoidances-chips",
    m.avoidances,
    (id) => state.avoidances.includes(id),
    (id) => {
      toggleArrayItem(state.avoidances, id);
    },
    "avoid-chip"
  );
}

function renderOwnedList() {
  const list = document.getElementById("owned-list");
  list.innerHTML = "";
  if (!state.ownedProducts.length) {
    list.innerHTML = '<div class="helper-text">No owned products added yet.</div>';
    return;
  }
  state.ownedProducts.forEach((item, idx) => {
    const p = item.preview;
    const div = document.createElement("div");
    div.className = "owned-pill";
    const actives = (p.key_ingredients || []).map(prettyLabel).join(", ");
    div.innerHTML = `
      <div class="owned-pill-info">
        <strong>${p.name}</strong>
        <span>${prettyLabel(p.category)} · $0 new spend${actives ? ` · Actives: ${actives}` : ""}</span>
      </div>
      <button type="button" class="remove-btn" title="Remove">&times;</button>
    `;
    div.querySelector(".remove-btn").addEventListener("click", () => {
      state.ownedProducts.splice(idx, 1);
      renderOwnedList();
    });
    list.appendChild(div);
  });
}

async function addOwnedItem(payload) {
  const res = await fetch("/api/owned/resolve", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) return;
  const preview = await res.json();
  state.ownedProducts.push({ ...payload, preview });
  renderOwnedList();
}

function collectProfile(budgetOverride = null) {
  const budgetVal =
    budgetOverride !== null
      ? Number(budgetOverride)
      : Math.max(0, Number(document.getElementById("initial-budget-input").value || 0));

  return {
    domains: [...state.domains],
    skin_type: state.domains.includes("skincare") ? state.skinType : null,
    hair_type: state.domains.includes("haircare") ? state.hairType : null,
    hair_traits: [...state.hairTraits],
    skincare_goals: [...state.skincareGoals],
    haircare_goals: [...state.haircareGoals],
    avoidances: [...state.avoidances],
    concerns_text: document.getElementById("concerns-input").value.trim(),
    budget_usd: budgetVal,
    owned_products: state.ownedProducts.map((o) =>
      o.product_id ? { product_id: o.product_id } : { custom_name: o.custom_name }
    ),
    ai_mode: "auto",
  };
}

async function generateRoutine(profile) {
  const btn = document.getElementById("generate-btn");
  btn.disabled = true;
  btn.textContent = "Running AI Agent...";
  try {
    const res = await fetch("/api/routine/generate", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(profile),
    });
    if (!res.ok) throw new Error("Failed to generate routine");
    const data = await res.json();
    state.lastProfile = profile;
    state.lastResponse = data;
    renderDashboard(data, false);
  } finally {
    btn.disabled = false;
    btn.textContent = "Build Personalized Routine";
  }
}

async function rebalanceRoutine(newBudget) {
  if (!state.lastProfile || !state.lastResponse) return;
  const req = {
    profile: state.lastProfile,
    new_budget_usd: Number(newBudget),
    previous_steps: state.lastResponse.steps,
  };
  const res = await fetch("/api/routine/rebalance", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(req),
  });
  if (!res.ok) return;
  const data = await res.json();
  state.lastProfile = { ...state.lastProfile, budget_usd: Number(newBudget) };
  state.lastResponse = data;
  document.getElementById("initial-budget-input").value = newBudget;
  updateBudgetHint();
  renderDashboard(data, true);
}

function renderDashboard(data, showDiff) {
  document.getElementById("empty-state").classList.add("hidden");
  document.getElementById("results-dashboard").classList.remove("hidden");

  // Metrics
  document.getElementById("metric-spend").textContent = formatMoney(data.total_new_spend_usd);
  document.getElementById("metric-budget-sub").textContent = `of ${formatMoney(data.budget_usd)} budget`;
  document.getElementById("metric-remaining").textContent = formatMoney(data.remaining_budget_usd);
  document.getElementById("metric-saved").textContent = formatMoney(data.owned_savings_usd);
  const ownedCount = data.steps.filter((s) => s.status === "owned").length;
  document.getElementById("metric-owned-count").textContent = `${ownedCount} item${ownedCount === 1 ? "" : "s"} reused`;
  document.getElementById("metric-monthly").textContent = formatMoney(data.estimated_monthly_cost_usd);

  // Slider & bar
  const slider = document.getElementById("live-budget-slider");
  slider.value = Math.min(180, Math.max(15, data.budget_usd));
  document.getElementById("slider-budget-display").textContent = formatMoney(data.budget_usd);
  const pct = data.budget_usd > 0 ? Math.min(100, (data.total_new_spend_usd / data.budget_usd) * 100) : 0;
  document.getElementById("spend-bar-fill").style.width = `${pct.toFixed(1)}%`;

  // Update tier pill labels for currency
  document.querySelectorAll(".tier-pill").forEach((pill) => {
    const b = Number(pill.dataset.budget);
    const labelPrefix = pill.textContent.split("·")[0].trim();
    pill.textContent = `${labelPrefix} · ${formatMoney(b)}`;
  });

  // Diff panel
  const diffPanel = document.getElementById("budget-diff-panel");
  const diffList = document.getElementById("budget-diff-list");
  const realDiffs = (data.budget_diff || []).filter((d) => d.action !== "kept");
  if (showDiff && realDiffs.length > 0) {
    diffPanel.classList.remove("hidden");
    diffList.innerHTML = realDiffs
      .map((d) => {
        const deltaStr =
          d.price_delta_usd === 0
            ? "$0"
            : d.price_delta_usd > 0
            ? `+${formatMoney(d.price_delta_usd)}`
            : `-${formatMoney(Math.abs(d.price_delta_usd))}`;
        const swapText =
          d.action === "removed"
            ? `${d.previous_product} removed`
            : d.action === "added"
            ? `Added ${d.new_product}`
            : `${d.previous_product} → ${d.new_product}`;
        return `
          <div class="diff-item">
            <div>
              <strong>${d.slot_label}: ${swapText}</strong>
              <div class="helper-text" style="margin:2px 0 0;">${d.reason}</div>
            </div>
            <span class="diff-badge diff-${d.action}">${d.action} (${deltaStr})</span>
          </div>
        `;
      })
      .join("");
  } else if (!showDiff) {
    diffPanel.classList.add("hidden");
  }

  // Summary & Warnings
  document.getElementById("ai-mode-badge").textContent =
    data.ai_mode_used === "llm_agent" ? `LLM Tool Agent · ${data.model_used}` : `Local Hybrid RAG + MCKP`;
  document.getElementById("routine-summary-text").textContent = data.summary;

  const warningsBox = document.getElementById("warnings-box");
  if (data.warnings && data.warnings.length) {
    warningsBox.classList.remove("hidden");
    warningsBox.innerHTML = `<strong>Clinical &amp; Budget Notices</strong><ul>${data.warnings
      .map((w) => `<li>${w}</li>`)
      .join("")}</ul>`;
  } else {
    warningsBox.classList.add("hidden");
  }

  // Routine Steps
  const stepsGrid = document.getElementById("routine-steps-grid");
  stepsGrid.innerHTML = data.steps
    .map((s) => {
      const isOwned = s.status === "owned";
      const priceHtml = isOwned
        ? `<span class="price-tag owned">OWNED · ${formatMoney(0)}</span>`
        : `<span class="price-tag">${formatMoney(s.effective_cost_usd)}</span>`;
      const ings = (s.key_ingredients || [])
        .map((i) => `<span class="ing-tag">${prettyLabel(i)}</span>`)
        .join("");
      const supplyInfo = s.estimated_days_supply ? `<span>~${s.estimated_days_supply} days supply</span>` : "";
      return `
        <article class="step-card ${isOwned ? "is-owned" : ""}">
          <div class="step-top">
            <span class="slot-tag">${s.domain} · ${s.slot_label} ${s.is_core ? "• Core" : "• Targeted"}</span>
            ${priceHtml}
          </div>
          <div class="step-title">${s.name}</div>
          <div class="step-meta">
            <span>Brand: ${s.brand}</span>
            <span>Use: ${s.usage_time}</span>
            ${supplyInfo}
          </div>
          <div class="match-bar-row">
            <span>${Math.round(s.match_score)}% match</span>
            <div class="match-bar"><div style="width:${Math.min(100, s.match_score)}%;"></div></div>
          </div>
          <div class="ing-tags">${ings}</div>
          <p class="step-rationale">${s.rationale}</p>
        </article>
      `;
    })
    .join("");

  // Schedule
  const renderScheduleList = (elId, items) => {
    const el = document.getElementById(elId);
    if (!items || !items.length) {
      el.innerHTML = '<li class="helper-text">No steps in this block.</li>';
      return;
    }
    el.innerHTML = items
      .map(
        (it) => `
        <li>
          <strong>${it.product_name}</strong> ${it.status === "owned" ? '<span class="badge-zero">Owned</span>' : ""}
          <span class="sch-sub">${it.slot_label} · ${it.usage_note}</span>
        </li>
      `
      )
      .join("");
  };
  renderScheduleList("schedule-am", data.schedule.am);
  renderScheduleList("schedule-pm", data.schedule.pm);
  renderScheduleList("schedule-hair", data.schedule.haircare);

  // Interactions
  const synEl = document.getElementById("synergies-list");
  synEl.innerHTML =
    data.synergies && data.synergies.length
      ? data.synergies
          .map(
            (s) => `
          <div class="interaction-item synergy">
            <strong>✓ ${s.title}</strong>
            <div>${s.explanation}</div>
            <div class="helper-text" style="margin:4px 0 0;">Products: ${s.products.join(" + ")}</div>
          </div>
        `
          )
          .join("")
      : '<p class="helper-text">No specific paired active synergies required — routine focuses on clean fundamentals.</p>';

  const confEl = document.getElementById("conflicts-list");
  confEl.innerHTML =
    data.conflicts && data.conflicts.length
      ? data.conflicts
          .map(
            (c) => `
          <div class="interaction-item conflict-${c.severity || "medium"}">
            <strong>⚠ ${c.title} (${(c.severity || "medium").toUpperCase()})</strong>
            <div>${c.explanation}</div>
            ${c.resolution ? `<div style="margin-top:4px;"><em>Tip: ${c.resolution}</em></div>` : ""}
          </div>
        `
          )
          .join("")
      : '<div class="interaction-item synergy"><strong>✓ Zero Ingredient Conflicts Detected</strong><div>All recommended and owned products layer safely together.</div></div>';

  // Tool Trace
  document.getElementById("trace-count-badge").textContent = `${data.tool_trace.length} tool calls`;
  document.getElementById("tool-trace-list").innerHTML = data.tool_trace
    .map(
      (t) => `
      <div class="trace-item">
        <div class="trace-item-top">
          <span>#${t.step} ${t.tool_name}(${JSON.stringify(t.arguments)})</span>
          <span>${t.duration_ms.toFixed(1)} ms</span>
        </div>
        <div>${t.summary}</div>
      </div>
    `
    )
    .join("");
}

function renderCatalogGrid() {
  const q = (document.getElementById("catalog-search-input")?.value || "").trim().toLowerCase();
  const dom = document.getElementById("catalog-domain-filter")?.value || "";
  const grid = document.getElementById("catalog-grid");
  if (!grid) return;

  const filtered = state.catalog.filter((p) => {
    if (dom && p.domain !== dom) return false;
    if (q) {
      const text = `${p.brand} ${p.name} ${p.category} ${p.key_ingredients.join(" ")} ${p.target_goals.join(" ")} ${p.description}`.toLowerCase();
      return text.includes(q);
    }
    return true;
  });

  grid.innerHTML = filtered
    .map(
      (p) => `
      <div class="cat-card">
        <div class="cat-card-head">
          <span>${p.name}</span>
          <span>${formatMoney(p.price_usd)}</span>
        </div>
        <span class="slot-tag">${p.domain} · ${prettyLabel(p.category)} · ★ ${p.rating}</span>
        <p class="cat-card-desc">${p.description}</p>
        <div class="ing-tags">${p.key_ingredients.map((i) => `<span class="ing-tag">${prettyLabel(i)}</span>`).join("")}</div>
      </div>
    `
    )
    .join("");
}

function updateBudgetHint() {
  const val = Number(document.getElementById("initial-budget-input").value || 0);
  document.getElementById("budget-input-hint").textContent = `USD (~${(val * KZT_RATE).toLocaleString("en-US")} ₸)`;
}

async function applyPreset(key) {
  const p = PRESETS[key];
  if (!p) return;
  state.domains = [...p.domains];
  state.skinType = p.skinType;
  state.hairType = p.hairType;
  state.hairTraits = [...p.hairTraits];
  state.skincareGoals = [...p.skincareGoals];
  state.haircareGoals = [...p.haircareGoals];
  state.avoidances = [...p.avoidances];
  state.ownedProducts = [];

  document.querySelectorAll("#domain-selector .seg-btn").forEach((b) => {
    b.classList.toggle("active", b.dataset.domains === state.domains.join(","));
  });
  document.getElementById("concerns-input").value = p.concerns;
  document.getElementById("initial-budget-input").value = p.budget;
  updateBudgetHint();
  renderFormChips();

  for (const o of p.owned) {
    await addOwnedItem(o);
  }
  renderOwnedList();

  await generateRoutine(collectProfile(p.budget));
}

function bindEvents() {
  // Currency switch
  document.querySelectorAll(".currency-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.currency = btn.dataset.currency;
      document.querySelectorAll(".currency-btn").forEach((b) => b.classList.toggle("active", b === btn));
      if (state.lastResponse) renderDashboard(state.lastResponse, false);
      renderCatalogGrid();
    });
  });

  // Presets
  document.querySelectorAll(".preset-btn").forEach((btn) => {
    btn.addEventListener("click", () => applyPreset(btn.dataset.preset));
  });

  // Domain selector
  document.querySelectorAll("#domain-selector .seg-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.domains = btn.dataset.domains.split(",");
      document.querySelectorAll("#domain-selector .seg-btn").forEach((b) => b.classList.toggle("active", b === btn));
      renderFormChips();
    });
  });

  // Owned products adders
  document.getElementById("add-catalog-owned-btn").addEventListener("click", async () => {
    const sel = document.getElementById("catalog-owned-select");
    if (!sel.value) return;
    await addOwnedItem({ product_id: sel.value });
    sel.value = "";
  });

  document.getElementById("add-custom-owned-btn").addEventListener("click", async () => {
    const inp = document.getElementById("custom-owned-input");
    const name = inp.value.trim();
    if (!name) return;
    await addOwnedItem({ custom_name: name });
    inp.value = "";
  });

  document.getElementById("initial-budget-input").addEventListener("input", updateBudgetHint);

  // Submit form
  document.getElementById("profile-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    await generateRoutine(collectProfile());
  });

  // Live Budget Slider (debounced smooth rebalance)
  const slider = document.getElementById("live-budget-slider");
  slider.addEventListener("input", () => {
    document.getElementById("slider-budget-display").textContent = formatMoney(Number(slider.value));
    clearTimeout(state.rebalanceTimer);
    state.rebalanceTimer = setTimeout(() => {
      rebalanceRoutine(Number(slider.value));
    }, 120);
  });

  // Budget tier quick pills
  document.querySelectorAll(".tier-pill").forEach((pill) => {
    pill.addEventListener("click", () => {
      const b = Number(pill.dataset.budget);
      slider.value = b;
      rebalanceRoutine(b);
    });
  });

  document.getElementById("clear-diff-btn").addEventListener("click", () => {
    document.getElementById("budget-diff-panel").classList.add("hidden");
  });

  // Tabs
  document.querySelectorAll(".tab-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const target = btn.dataset.tab;
      document.querySelectorAll(".tab-btn").forEach((b) => b.classList.toggle("active", b === btn));
      document.querySelectorAll(".tab-content").forEach((c) => c.classList.toggle("active", c.id === `tab-${target}`));
    });
  });

  // Catalog search
  document.getElementById("catalog-search-input").addEventListener("input", renderCatalogGrid);
  document.getElementById("catalog-domain-filter").addEventListener("change", renderCatalogGrid);

  renderOwnedList();
}

init();
