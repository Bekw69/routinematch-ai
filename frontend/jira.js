/* Feedback & Jira Cloud integration: report bugs/catalog issues/ideas + live Jira team board. */

const feedbackState = {
  tab: "report",
  category: "bug",
  productId: null,
  productName: "",
  jiraConfigured: false,
  jiraProjectKey: "MSC",
  jiraBoardUrl: "",
  issues: [],
  board: null,
};

const FEEDBACK_CATEGORIES = [
  ["bug", msg("Ошибка")],
  ["catalog", msg("Цена или фото")],
  ["idea", msg("Идея")],
];

function setFeedbackTab(tab) {
  feedbackState.tab = tab;
  document.querySelectorAll("[data-fb-tab]").forEach((btn) => {
    const active = btn.dataset.fbTab === tab;
    btn.classList.toggle("active", active);
    btn.setAttribute("aria-selected", String(active));
    btn.tabIndex = active ? 0 : -1;
  });
  document.getElementById("fb-panel-report")?.classList.toggle("hidden", tab !== "report");
  document.getElementById("fb-panel-board")?.classList.toggle("hidden", tab !== "board");
  if (tab === "board") loadJiraBoard();
}

function renderFeedbackCategories() {
  const host = document.getElementById("fb-category-segment");
  if (!host) return;
  host.innerHTML = FEEDBACK_CATEGORIES.map(([id, label]) =>
    `<button type="button" aria-pressed="${id === feedbackState.category}" data-fb-cat="${id}">${t(label)}</button>`
  ).join("");
  host.querySelectorAll("[data-fb-cat]").forEach((btn) => {
    btn.addEventListener("click", () => {
      feedbackState.category = btn.dataset.fbCat;
      renderFeedbackCategories();
    });
  });
}

function renderFeedbackProductContext() {
  const box = document.getElementById("fb-product-context");
  if (!box) return;
  if (!feedbackState.productName) {
    box.classList.add("hidden");
    box.innerHTML = "";
    return;
  }
  box.classList.remove("hidden");
  box.innerHTML = `
    <span class="muted small">${t("Связанный товар:")} <strong>${escapeHtml(feedbackState.productName)}</strong></span>
    <button type="button" class="btn-link small" id="fb-clear-product">${t("Убрать")}</button>`;
  box.querySelector("#fb-clear-product")?.addEventListener("click", () => {
    feedbackState.productId = null;
    feedbackState.productName = "";
    renderFeedbackProductContext();
  });
}

function openFeedbackModal({ category = "bug", productId = null, productName = "", tab = "report" } = {}) {
  feedbackState.category = category;
  feedbackState.productId = productId || null;
  feedbackState.productName = productName || "";
  const sumEl = document.getElementById("fb-summary-input");
  const descEl = document.getElementById("fb-desc-input");
  if (sumEl) sumEl.value = "";
  if (descEl) descEl.value = "";
  const errEl = document.getElementById("fb-error-box");
  if (errEl) {
    errEl.textContent = "";
    errEl.classList.add("hidden");
  }
  renderFeedbackCategories();
  renderFeedbackProductContext();
  setFeedbackTab(tab);
  openModal("feedback-modal");
  loadFeedbackIssues();
  if (tab === "report") requestAnimationFrame(() => sumEl?.focus());
}

async function loadFeedbackIssues() {
  const statusEl = document.getElementById("fb-jira-status");
  const listEl = document.getElementById("fb-issues-list");
  if (!listEl) return;
  try {
    const res = await api("/api/feedback");
    feedbackState.jiraConfigured = Boolean(res.jira_configured);
    feedbackState.jiraProjectKey = res.jira_project_key || "MSC";
    feedbackState.jiraBoardUrl = res.jira_board_url || "";
    feedbackState.issues = res.issues || [];
    if (statusEl) {
      statusEl.innerHTML = feedbackState.jiraConfigured
        ? `<span class="jira-status-dot on" aria-hidden="true"></span>${t("Jira подключена: проект {key}", { key: escapeHtml(feedbackState.jiraProjectKey) })}`
        : `<span class="jira-status-dot" aria-hidden="true"></span>${t("Локальный режим · обращения сохраняются в базу, пока Jira не подключена в .env")}`;
    }
    renderFeedbackIssuesList();
  } catch (err) {
    listEl.innerHTML = `<p class="muted small">${escapeHtml(err.message)}</p>`;
  }
}

function feedbackCategoryLabel(cat) {
  const found = FEEDBACK_CATEGORIES.find(([id]) => id === cat);
  return found ? t(found[1]) : cat;
}

function renderFeedbackIssuesList() {
  const listEl = document.getElementById("fb-issues-list");
  if (!listEl) return;
  if (!feedbackState.issues.length) {
    listEl.innerHTML = `<p class="muted small">${t("Вы ещё не отправляли обращений.")}</p>`;
    return;
  }
  listEl.innerHTML = feedbackState.issues.map((it) => {
    const keyBadge = it.jira_key
      ? (it.jira_url
        ? `<a class="jira-key jira-key-synced" href="${escapeHtml(it.jira_url)}" target="_blank" rel="noopener noreferrer">${escapeHtml(it.jira_key)}</a>`
        : `<span class="jira-key jira-key-synced">${escapeHtml(it.jira_key)}</span>`)
      : `<span class="jira-key">${escapeHtml(it.local_key)}</span>`;
    const syncText = it.sync_status === "synced"
      ? t("В Jira")
      : it.sync_status === "failed"
      ? t("Ошибка отправки в Jira")
      : t("Сохранено локально");
    const canRetry = feedbackState.jiraConfigured && it.sync_status !== "synced";
    return `
      <article class="fb-ticket">
        <div class="fb-ticket-top">
          <div class="fb-ticket-badges">
            ${keyBadge}
            <span class="db-badge">${escapeHtml(feedbackCategoryLabel(it.category))}</span>
            <span class="muted small">${escapeHtml(syncText)}</span>
          </div>
          <div class="fb-ticket-actions">
            ${canRetry ? `<button type="button" class="btn-link small" data-fb-sync="${escapeHtml(it.id)}">${t("Отправить в Jira")}</button>` : ""}
            <button type="button" class="icon-close fb-del-btn" data-fb-delete="${escapeHtml(it.id)}" aria-label="${t("Удалить")}">&times;</button>
          </div>
        </div>
        <strong class="fb-ticket-title">${escapeHtml(it.summary)}</strong>
        ${it.product_name ? `<span class="muted small">${escapeHtml(it.product_name)}</span>` : ""}
        ${it.description ? `<p class="muted small fb-ticket-desc">${escapeHtml(it.description)}</p>` : ""}
        ${it.sync_error ? `<p class="danger-text small">${escapeHtml(it.sync_error)}</p>` : ""}
      </article>`;
  }).join("");

  listEl.querySelectorAll("[data-fb-sync]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      btn.disabled = true;
      try {
        const res = await api(`/api/feedback/${encodeURIComponent(btn.dataset.fbSync)}/sync`, { method: "POST" });
        showToast(t("Отправлено в Jira: {key}", { key: res.issue.jira_key }));
        await loadFeedbackIssues();
      } catch (err) {
        showToast(err.message);
        await loadFeedbackIssues();
      }
    });
  });

  listEl.querySelectorAll("[data-fb-delete]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      try {
        await api(`/api/feedback/${encodeURIComponent(btn.dataset.fbDelete)}`, { method: "DELETE" });
        await loadFeedbackIssues();
      } catch (err) {
        showToast(err.message);
      }
    });
  });
}

async function submitFeedbackForm(e) {
  e.preventDefault();
  const sumInput = document.getElementById("fb-summary-input");
  const descInput = document.getElementById("fb-desc-input");
  const errBox = document.getElementById("fb-error-box");
  const submitBtn = document.getElementById("fb-submit-btn");
  const summary = (sumInput?.value || "").trim();
  const description = (descInput?.value || "").trim();

  if (summary.length < 3) {
    if (errBox) {
      errBox.textContent = t("Напишите короткий заголовок (от 3 символов).");
      errBox.classList.remove("hidden");
    }
    sumInput?.focus();
    return;
  }
  errBox?.classList.add("hidden");
  submitBtn.disabled = true;
  try {
    const res = await api("/api/feedback", {
      method: "POST",
      body: JSON.stringify({
        category: feedbackState.category,
        summary,
        description,
        product_id: feedbackState.productId,
        product_name: feedbackState.productName,
        page_view: state.activeView || "home",
      }),
    });
    const created = res.issue;
    if (sumInput) sumInput.value = "";
    if (descInput) descInput.value = "";
    feedbackState.productId = null;
    feedbackState.productName = "";
    renderFeedbackProductContext();
    await loadFeedbackIssues();
    if (created.sync_status === "synced" && created.jira_key) {
      showToast(t("Создана задача в Jira: {key}", { key: created.jira_key }));
    } else if (created.sync_status === "failed") {
      showToast(t("Сохранено локально ({key}), Jira сейчас недоступна", { key: created.local_key }));
    } else {
      showToast(t("Обращение сохранено: {key}", { key: created.local_key }));
    }
  } catch (err) {
    if (errBox) {
      errBox.textContent = err.message;
      errBox.classList.remove("hidden");
    }
  } finally {
    submitBtn.disabled = false;
  }
}

async function loadJiraBoard() {
  const banner = document.getElementById("jira-board-banner");
  const colsHost = document.getElementById("jira-board-columns");
  if (!colsHost) return;
  colsHost.innerHTML = `<p class="muted small">${t("Загружаем задачи…")}</p>`;
  try {
    const res = await api("/api/jira/board");
    feedbackState.board = res;
    if (banner) {
      const linkHtml = res.jira_board_url
        ? ` <a class="btn-link" href="${escapeHtml(res.jira_board_url)}" target="_blank" rel="noopener noreferrer">${t("Открыть в Jira")}</a>`
        : "";
      banner.innerHTML = res.source === "jira_live"
        ? `<span class="jira-status-dot on" aria-hidden="true"></span>${t("Живая доска Jira Cloud: проект {key}", { key: escapeHtml(res.jira_project_key) })}${linkHtml}`
        : `<span class="jira-status-dot" aria-hidden="true"></span>${t("Локальный бэклог команды (jira/backlog.csv). Подключите .env для живой синхронизации с Jira.")}`;
    }
    renderJiraBoardColumns(res.issues || []);
  } catch (err) {
    colsHost.innerHTML = `<div class="alert alert-danger">${escapeHtml(err.message)}</div>`;
  }
}

function renderJiraBoardColumns(issues) {
  const colsHost = document.getElementById("jira-board-columns");
  if (!colsHost) return;
  const cols = [
    ["todo", t("К выполнению")],
    ["in_progress", t("В работе")],
    ["done", t("Готово")],
  ];
  colsHost.innerHTML = cols.map(([bucket, label]) => {
    const items = issues.filter((it) => it.status_bucket === bucket);
    return `
      <div class="jira-col">
        <div class="jira-col-head">
          <h4>${label}</h4>
          <span class="muted small">${items.length}</span>
        </div>
        <div class="jira-col-list">
          ${items.length ? items.map((it) => `
            <article class="jira-card">
              <div class="jira-card-top">
                ${it.url
                  ? `<a class="jira-key jira-key-synced" href="${escapeHtml(it.url)}" target="_blank" rel="noopener noreferrer">${escapeHtml(it.key)}</a>`
                  : `<span class="jira-key">${escapeHtml(it.key)}</span>`}
                <span class="jira-type">${escapeHtml(it.issue_type)}</span>
                ${it.story_points ? `<span class="jira-sp">${it.story_points} SP</span>` : ""}
              </div>
              <div class="jira-card-title">${escapeHtml(it.summary)}</div>
              <div class="jira-card-meta">
                ${it.sprint ? `<span>${escapeHtml(it.sprint)}</span>` : ""}
                ${it.assignee ? `<span translate="no">${escapeHtml(it.assignee)}</span>` : ""}
              </div>
            </article>`).join("") : `<p class="muted small">${t("Нет задач")}</p>`}
        </div>
      </div>`;
  }).join("");
}

function bindJiraEvents() {
  document.getElementById("open-feedback-modal-btn")?.addEventListener("click", () => openFeedbackModal());
  document.getElementById("feedback-form")?.addEventListener("submit", submitFeedbackForm);
  document.querySelectorAll("[data-fb-tab]").forEach((btn) => {
    btn.addEventListener("click", () => setFeedbackTab(btn.dataset.fbTab));
  });
}
