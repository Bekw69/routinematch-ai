/* Today: what to use now, what runs out, what was spent. Also the purchase and analogue dialogs and the memory list. */

const PERIOD_TABS = [["am", "Утро"], ["pm", "Вечер"], ["any", "Когда нужно"]];
const MEMORY_KINDS = [["allergy", "Аллергия"], ["dislike", "Не люблю"], ["like", "Люблю"]];

// The calendar day on the user's clock, not in UTC.
function localDay(date = new Date()) {
  return [date.getFullYear(), date.getMonth() + 1, date.getDate()].map((n) => String(n).padStart(2, "0")).join("-");
}
const dayOf = (iso) => new Date(`${iso}T00:00:00`);
const dayText = (iso) => dayOf(iso).toLocaleDateString("ru-RU", { day: "numeric", month: "long" });
const daysText = (n) => `${n}\u00a0${pluralRu(n, "день", "дня", "дней")}`;
const shelfItem = (id) => state.shelf.find((it) => it.id === id);
const endOf = (id) => state.today?.ends.find((e) => e.item_id === id);
const allergies = () => (state.memories || []).filter((m) => m.kind === "allergy");
const blockReason = (productId) =>
  (state.memories || []).find((m) => m.kind !== "like" && m.product_ids.includes(productId))?.text || "";

function homeView() {
  return state.shelf.some((it) => it.status === "using" && it.in_active_routine) ? "today" : "routine";
}

let todayRequest = 0;
async function loadToday() {
  const request = ++todayRequest;
  try {
    const data = await api(`/api/today?day=${localDay()}`);
    if (request !== todayRequest) return; // a newer answer is on its way
    state.today = data;
    renderTodayView();
    renderShelfView();
  } catch (err) {
    showToast(err.message);
  }
}

/* ---------- The shelf of the day ---------- */
function renderTodayView() {
  const data = state.today;
  if (!data) return;
  document.getElementById("today-date").textContent = capitalize(
    dayOf(data.day).toLocaleDateString("ru-RU", { weekday: "long", day: "numeric", month: "long" }));
  const filled = PERIOD_TABS.filter(([id]) => data.periods[id].length);
  document.getElementById("today-empty").classList.toggle("hidden", Boolean(filled.length));
  document.getElementById("today-care").classList.toggle("hidden", !filled.length);
  document.getElementById("today-empty-btn").textContent = state.routine ? "Открыть план" : "Подобрать уход";
  if (filled.length) renderCare(filled);
  renderWeek();
  renderEnds();
  renderSpending();

  const flagged = state.shelf.filter((it) => it.status === "using" && it.allergy_hits?.length);
  document.getElementById("today-alerts").innerHTML = flagged.map((it) =>
    `<p class="alert alert-danger">Проверьте «${escapeHtml(it.name)}»: в составе или названии есть «${escapeHtml(it.allergy_hits.join(", "))}» из вашего списка аллергий.</p>`).join("");
}

function renderCare(filled) {
  if (!filled.some(([id]) => id === state.carePeriod)) {
    const now = new Date().getHours() < 15 ? "am" : "pm";
    state.carePeriod = (filled.find(([id]) => id === now) || filled[0])[0];
  }
  const tabs = document.getElementById("today-tabs");
  tabs.innerHTML = filled.map(([id, name]) =>
    `<button type="button" class="pill ${id === state.carePeriod ? "active" : ""}" aria-pressed="${id === state.carePeriod}" data-period="${id}">${name}</button>`).join("");
  tabs.querySelectorAll("button").forEach((btn) => btn.addEventListener("click", () => {
    state.carePeriod = btn.dataset.period;
    renderTodayView();
    document.querySelector(`#today-tabs [data-period=${state.carePeriod}]`).focus();
  }));

  const period = state.carePeriod;
  const rows = state.today.periods[period].filter((row) => shelfItem(row.item_id));
  const daily = rows.filter((row) => !row.weekly);
  const left = daily.filter((row) => !row.done).length;
  const cards = rows.map((row, i) => {
    const it = shelfItem(row.item_id);
    return { ...it, mark: row.item_id, done: row.done, order: period === "any" ? 0 : i + 1, tag: tagLabel(it.category),
             tagNote: row.done ? "Готово" : row.weekly ? weeklyNote(it.usage_time) : "" };
  });
  const host = document.getElementById("today-cabinet");
  host.innerHTML = renderCabinet(period === "any" ? groupByZone(cards) : [{ domain: "", title: "", items: cards }]);
  host.querySelectorAll("[data-mark]").forEach((btn) => btn.addEventListener("click", () => saveMark(btn)));

  document.getElementById("today-progress").textContent = period === "any"
    ? "Отмечайте, когда пользуетесь. На серию дней это не влияет."
    : left ? `Осталось ${left} из ${daily.length}. Нажмите на средство, когда нанесли.`
    : daily.length ? `${period === "am" ? "Утро" : "Вечер"} готово.` : "Эти средства нужны не каждый день.";
  document.getElementById("today-all-btn").classList.toggle("hidden", period === "any" || !left);
}

const weeklyNote = (usage) => (String(usage).match(/\d(?:[–-]\d)?/)?.[0] || "") + " в нед.";

async function saveMark(btn) {
  const itemId = btn?.dataset.mark || null;
  const done = btn ? btn.getAttribute("aria-pressed") !== "true" : true;
  const before = state.today.streak;
  todayRequest++; // an earlier load must not overwrite this answer
  try {
    state.today = await api("/api/today/marks", {
      method: "PUT",
      body: JSON.stringify({ day: localDay(), period: state.carePeriod, item_id: itemId, done }),
    });
    renderTodayView();
    if (itemId) document.querySelector(`[data-mark="${itemId}"]`)?.focus();
    if (state.today.streak > before) showToast(`${daysText(state.today.streak)} подряд`);
  } catch (err) {
    showToast(err.message);
  }
}

function renderWeek() {
  const { week, streak, periods } = state.today;
  const used = week.some((d) => d.am || d.pm);
  const box = document.getElementById("today-week");
  box.classList.toggle("hidden", !used && !periods.am.length && !periods.pm.length);
  const cells = (key, name) => week.map((d) =>
    `<td><span class="week-dot ${d[key] ? "on" : ""}"><span class="sr-only">${name} ${dayText(d.day)}: ${d[key] ? "готово" : "не отмечено"}</span></span></td>`).join("");
  box.innerHTML = `
    <p class="week-streak">${streak ? `${daysText(streak)} подряд` : "Серия начнётся с первого отмеченного утра или вечера"}</p>
    <table class="week">
      <thead><tr><td></td>${week.map((d, i) => `<th scope="col" class="${i === 6 ? "now" : ""}">${dayOf(d.day).toLocaleDateString("ru-RU", { weekday: "short" })}</th>`).join("")}</tr></thead>
      <tbody>
        <tr><th scope="row">Утро</th>${cells("am", "Утро")}</tr>
        <tr><th scope="row">Вечер</th>${cells("pm", "Вечер")}</tr>
      </tbody>
    </table>`;
}

/* ---------- Running out ---------- */
function endText(end) {
  if (!end || end.missing) return "";
  if (!end.days_left) return end.reason === "pao" ? "Срок после открытия вышел" : end.replace ? "Пора заменить" : "По расчёту уже закончилось";
  const what = end.reason === "pao" ? "Хранить ещё" : end.replace ? "Заменить через" : "Хватит ещё на";
  return `${what} ${daysText(end.days_left)}, до ${dayText(end.ends_on)}`;
}

function renderEndRow(end) {
  const it = shelfItem(end.item_id);
  const ask = end.missing === "opened_date"
    ? `<label class="end-ask"><span>Когда открыли?</span><input type="date" max="${localDay()}" data-opened="${it.id}" /></label>`
    : end.missing === "supply"
    ? `<button type="button" class="btn-ghost btn-sm" data-shelf-edit="${it.id}">Указать, на сколько хватает</button>` : "";
  const actions = ask || (end.days_left <= state.today.soon_days ? `
      ${end.analog_saving_usd ? `<button type="button" class="btn-secondary btn-sm" data-analogs="${it.id}">Найти дешевле</button>` : ""}
      <button type="button" class="btn-ghost btn-sm" data-bought="${it.id}">Куплено снова</button>` : "");
  return `
    <div class="end-row">
      ${renderPackTile(it)}
      <div class="end-main">
        <strong>${escapeHtml(it.name)}</strong>
        <span class="muted">${escapeHtml(endText(end) || slotLabel(it.category))}</span>
        ${end.missing ? "" : `<span class="end-bar" aria-hidden="true"><i class="${end.days_left <= 7 ? "low" : ""}" style="width:${Math.max(2, end.share_left * 100)}%"></i></span>`}
      </div>
      <div class="end-actions">${actions}</div>
    </div>`;
}

function renderEnds() {
  const ends = state.today.ends.filter((e) => shelfItem(e.item_id));
  const soon = ends.filter((e) => !e.missing && e.days_left <= state.today.soon_days);
  const later = ends.filter((e) => !soon.includes(e));
  const unknown = later.filter((e) => e.missing).length;
  const host = document.getElementById("today-ends");
  const wasOpen = host.querySelector("details")?.open;
  document.getElementById("today-ends-section").classList.toggle("hidden", !ends.length);
  host.innerHTML = `
    ${soon.map(renderEndRow).join("") || `<p class="muted">${unknown === ends.length ? "Укажите, когда открыли средства, и приложение подскажет, когда они закончатся." : "В ближайшие три недели ничего не закончится."}</p>`}
    ${later.length ? `<details class="fold" ${wasOpen || unknown === ends.length ? "open" : ""}>
      <summary>${unknown && unknown < later.length ? `Остальные средства, без даты ${unknown}` : unknown ? "Указать дату открытия" : "Остальные средства"}</summary>
      ${later.map(renderEndRow).join("")}</details>` : ""}`;
  host.querySelectorAll("[data-opened]").forEach((field) => field.addEventListener("change", async () => {
    if (!field.value || field.value > localDay()) return;
    try {
      await api(`/api/shelf/${field.dataset.opened}`, { method: "PATCH", body: JSON.stringify({ opened_date: field.value }) });
      await reloadWorkspace();
    } catch (err) { showToast(err.message); }
  }));
  bindShelfActions(host);
}

/* ---------- Spending ---------- */
function renderSpending() {
  const s = state.today.spending;
  const host = document.getElementById("today-spending");
  const section = document.getElementById("today-spending-section");
  section.classList.toggle("hidden", !s.purchases.length && !state.shelf.length);
  const monthName = (key) => dayOf(`${key}-01`).toLocaleDateString("ru-RU", { month: "long" });
  const top = Math.max(...s.months.map((m) => m.total_usd), 0.01);
  const opened = (id) => (host.querySelector(id)?.open ? "open" : "");
  const purchasesOpen = opened("#spend-purchases"), howOpen = opened("#spend-how");
  host.innerHTML = `
    <p class="spend-total">${formatMoneyFromUsd(s.month_total_usd)} <span>за ${monthName(s.month)}</span></p>
    ${s.months.length > 1 ? `
      <ol class="spend-bars">${s.months.map((m) => `
        <li class="${m.month === s.month ? "now" : ""}">
          <span class="spend-value">${m.total_usd ? formatMoneyFromUsd(m.total_usd) : "0"}</span>
          <i style="height:${Math.round((m.total_usd / top) * 96) + 2}px"></i>
          <span>${dayOf(`${m.month}-01`).toLocaleDateString("ru-RU", { month: "short" }).replace(".", "")}</span>
        </li>`).join("")}</ol>` : ""}
    ${s.estimate.counted ? `<p>Уход по расчёту стоит примерно <strong>${formatMoneyFromUsd(s.estimate.total_usd)}</strong> в месяц</p>` : ""}
    ${s.saved_usd ? `<p>Замены сберегут по расчёту <strong>${formatMoneyFromUsd(s.saved_usd)}</strong> за весь срок средств</p>` : ""}
    ${s.possible_saving_usd ? `<p class="muted">Похожие средства дешевле могут экономить до ${formatMoneyFromUsd(s.possible_saving_usd)} в месяц. <button type="button" class="btn-link" id="show-savings">Показать</button></p>` : ""}
    ${s.purchases.length ? `
      <details id="spend-purchases" class="fold" ${purchasesOpen}><summary>Все покупки</summary>
        ${s.purchases.map((p) => `
          <div class="pick-row">
            <div class="pick-row-info"><strong>${escapeHtml(p.name)}</strong><span>${escapeHtml([dayText(p.purchased_on), p.store_name].filter(Boolean).join(", "))}</span></div>
            <span class="item-price">${formatMoneyFromUsd(p.price_usd)}</span>
            <button type="button" class="icon-close" data-drop-purchase="${p.id}" aria-label="Удалить запись о покупке «${escapeHtml(p.name)}»">&times;</button>
          </div>`).join("")}
      </details>` : '<p class="muted">Нажимайте «Куплено» у средства в плане или на полке, и здесь появятся траты по месяцам.</p>'}
    <details id="spend-how" class="fold" ${howOpen}><summary>Как это считается</summary>${renderHowCounted(s)}</details>`;
  host.querySelector("#show-savings")?.addEventListener("click", openSavings);
  host.querySelectorAll("[data-drop-purchase]").forEach((btn) => btn.addEventListener("click", async () => {
    try {
      await api(`/api/purchases/${btn.dataset.dropPurchase}`, { method: "DELETE" });
      await loadToday();
      showToast("Запись удалена, средство осталось на полке");
    } catch (err) { showToast(err.message); }
  }));
}

/* Three sums are easy to mix up: what was paid, what care costs by estimate, and what could be saved. */
function renderHowCounted(s) {
  const it = state.shelf.find((i) => i.status === "using" && i.price_usd && i.estimated_days_supply);
  const example = it
    ? ` Например, «${it.name}»: ${formatMoneyFromUsd(it.price_usd)} ÷ ${it.estimated_days_supply} × 30 = ${formatMoneyFromUsd((it.price_usd * 30) / it.estimated_days_supply)}.` : "";
  const skipped = s.estimate.skipped
    ? ` Не вошли ${s.estimate.skipped}\u00a0${pluralRu(s.estimate.skipped, "средство", "средства", "средств")} без цены или срока.` : "";
  return renderFacts([
    ["Расходы", "Покупки за месяц, которые вы отметили кнопкой «Куплено». Это настоящие траты по вашим ценам."],
    ["Уход в месяц", `Оценка для средств на полке: цена ÷ на сколько дней хватает × 30.${example}${skipped}`],
    ["Экономия", "На сколько меньше стоил бы месяц, если заменить каждое средство самым выгодным из похожих. Это возможность, а не сбережённые деньги."],
    ["Цены", `Если вы не указали свою цену, берём ориентир каталога. Сегодня в магазине может быть иначе. ${rateNote()}`],
  ], "facts facts-wide");
}

/* ---------- Purchase dialog ---------- */
let purchase = null;
function openPurchase({ productId = null, shelfId = null, name, priceUsd, replacesId = null }) {
  purchase = { product_id: productId, shelf_item_id: shelfId, replaces_item_id: replacesId };
  const current = shelfId && shelfItem(shelfId);
  const stillOpen = current?.status === "using" && endOf(shelfId)?.days_left > 0;
  document.getElementById("purchase-name").textContent = name;
  document.getElementById("purchase-price").value = priceUsd ? usdToDisplayNumber(priceUsd) : "";
  const day = document.getElementById("purchase-day");
  day.value = day.max = localDay();
  document.getElementById("purchase-opened").checked = !stillOpen;
  openModal("purchase-modal");
}

async function savePurchase(event) {
  event.preventDefault();
  const value = document.getElementById("purchase-price").valueAsNumber;
  const rate = state.currency === "KZT" ? state.kztRate : 1;
  try {
    const result = await api("/api/purchases", {
      method: "POST",
      body: JSON.stringify({
        ...purchase,
        price_usd: value / rate, // not rounded, so the sum stays exactly what was paid
        purchased_on: document.getElementById("purchase-day").value,
        opened: document.getElementById("purchase-opened").checked,
      }),
    });
    closeModal("purchase-modal");
    applyWorkspaceState(result.workspace);
    renderAll();
    const saved = result.purchase.saved_usd;
    showToast(saved ? `Куплено. Экономия ${formatMoneyFromUsd(saved)}` : "Куплено, средство на полке");
  } catch (err) {
    showToast(err.message);
  }
}

/* ---------- Cheaper analogues ---------- */
async function openAnalogs(shelfId) {
  const it = shelfItem(shelfId);
  const host = document.getElementById("analogs-list");
  document.getElementById("analogs-title").textContent = "Похожее дешевле";
  host.innerHTML = '<p class="muted">Ищем похожие средства…</p>';
  openModal("analogs-modal");
  let data;
  try {
    data = await api(`/api/analogs?shelf_item_id=${encodeURIComponent(shelfId)}`);
  } catch (err) {
    host.innerHTML = `<p class="alert alert-danger">${escapeHtml(err.message)}</p>`;
    return;
  }
  const own = it.price_usd && it.estimated_days_supply ? (it.price_usd * 30) / it.estimated_days_supply : 0;
  const because = (a) => a.shared_ingredients.length
    ? `Общее в составе: ${a.shared_ingredients.slice(0, 3).join(", ")}`
    : a.shared_goals.length ? `Та же задача: ${a.shared_goals.slice(0, 2).join(", ")}` : "Тот же тип средства";
  host.innerHTML = `
    <p class="muted">Вместо «${escapeHtml(it.name)}»${own ? `, сейчас ${formatMoneyFromUsd(own)} в месяц` : ""}.</p>
    ${!data.comparable ? '<p>Чтобы сравнить, укажите цену и на сколько дней хватает средства.</p>'
      : !data.analogs.length ? "<p>Дешевле и похоже ничего не нашлось.</p>"
      : data.analogs.map((a) => `
        <div class="alt-card">
          ${renderPackTile(a)}
          <div class="alt-main">
            ${a.product_url ? `<a class="alt-name" href="${escapeHtml(a.product_url)}" target="_blank" rel="noopener noreferrer" title="Открыть в магазине">${escapeHtml(a.name)}</a>` : `<span class="alt-name">${escapeHtml(a.name)}</span>`}
            <span class="muted">${escapeHtml(because(a))}</span>
            <span><strong>Экономия ${formatMoneyFromUsd(a.monthly_saving_usd)} в месяц</strong></span>
          </div>
          <span class="item-price">${formatMoneyFromUsd(a.price_usd)}</span>
          <div class="item-quick"><button type="button" class="btn-link" data-take="${escapeHtml(a.product_id)}">Куплено</button></div>
        </div>`).join("") + `<p class="price-note">Сначала самые похожие. Сравниваем известные компоненты, назначение и стоимость за месяц: цена ÷ дни × 30. Полный состав может отличаться. ${catalogPriceNote()}</p>`}`;
  host.querySelectorAll("[data-take]").forEach((btn) => btn.addEventListener("click", () => {
    const a = data.analogs.find((x) => x.product_id === btn.dataset.take);
    closeModal("analogs-modal");
    openPurchase({ productId: a.product_id, name: a.name, priceUsd: a.price_usd, replacesId: shelfId });
  }));
}

function openSavings() {
  const rows = state.today.ends.filter((e) => e.analog_saving_usd && shelfItem(e.item_id)).sort((a, b) => b.analog_saving_usd - a.analog_saving_usd);
  document.getElementById("analogs-title").textContent = "Где можно сэкономить";
  const host = document.getElementById("analogs-list");
  host.innerHTML = rows.map((e) => {
    const it = shelfItem(e.item_id);
    return `
      <div class="end-row">
        ${renderPackTile(it)}
        <div class="end-main"><strong>${escapeHtml(it.name)}</strong><span class="muted">До ${formatMoneyFromUsd(e.analog_saving_usd)} в месяц</span></div>
        <div class="end-actions"><button type="button" class="btn-secondary btn-sm" data-analogs="${it.id}">Варианты</button></div>
      </div>`;
  }).join("") + `<p class="price-note">Вместе до ${formatMoneyFromUsd(state.today.spending.possible_saving_usd)} в месяц, если заменить всё. Это расчёт по ориентировочным ценам.</p>`;
  host.querySelectorAll("[data-analogs]").forEach((btn) => btn.addEventListener("click", () => openAnalogs(btn.dataset.analogs)));
  openModal("analogs-modal");
}

/* ---------- Memory ---------- */
function renderMemories() {
  const list = document.getElementById("memory-list");
  const effect = (m) => {
    const n = m.product_ids.length;
    if (m.kind === "like") return "Учитываем в подборе и ответах";
    if (n) return `Не предлагаем ${n} ${pluralRu(n, "товар", "товара", "товаров")}${m.recognized.length ? `: ${m.recognized.join(", ")}` : ""}`;
    return m.kind === "allergy" ? "В каталоге не найдено, проверяйте состав на упаковке" : "Учитываем в ответах ассистента";
  };
  list.innerHTML = state.memories.map((m) => `
    <div class="pick-row">
      <div class="pick-row-info"><strong>${escapeHtml(`${MEMORY_KINDS.find(([id]) => id === m.kind)[1]}: ${m.text}`)}</strong><span>${escapeHtml(effect(m))}</span></div>
      <button type="button" class="icon-close" data-forget="${m.id}" aria-label="Забыть «${escapeHtml(m.text)}»">&times;</button>
    </div>`).join("") + (allergies().length
    ? '<p class="price-note">В каталоге указаны только ключевые компоненты. При аллергии проверяйте полный состав на упаковке.</p>' : "");
  list.querySelectorAll("[data-forget]").forEach((btn) => btn.addEventListener("click", () => changeMemory(`/api/memories/${btn.dataset.forget}`, { method: "DELETE" }, "Запись удалена")));
  const kinds = document.getElementById("memory-kinds");
  state.memoryKind ||= "allergy";
  kinds.innerHTML = MEMORY_KINDS.map(([id, name]) => `<button type="button" class="chip ${id === state.memoryKind ? "selected" : ""}" aria-pressed="${id === state.memoryKind}" data-kind="${id}">${name}</button>`).join("");
  kinds.querySelectorAll("button").forEach((btn) => btn.addEventListener("click", () => {
    state.memoryKind = btn.dataset.kind;
    renderMemories();
    document.getElementById("memory-text").focus();
  }));
  document.getElementById("memory-text").placeholder = { allergy: "Например, ниацинамид", dislike: "Например, ваниль", like: "Например, лёгкие текстуры" }[state.memoryKind];
}

async function changeMemory(path, options, message) {
  try {
    const ws = await api(path, options);
    applyWorkspaceState(ws);
    renderAll();
    showToast(message);
    return true;
  } catch (err) {
    showToast(err.message);
    return false;
  }
}

function bindTodayEvents() {
  document.getElementById("today-all-btn").addEventListener("click", () => saveMark(null));
  document.getElementById("today-empty-btn").addEventListener("click", () => {
    switchView("routine");
    if (!state.routine) openWizard(1);
  });
  document.getElementById("purchase-form").addEventListener("submit", savePurchase);
  document.getElementById("memory-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const field = document.getElementById("memory-text");
    const text = field.value.trim();
    if (text.length < 2) return field.focus();
    if (await changeMemory("/api/memories", { method: "POST", body: JSON.stringify({ kind: state.memoryKind, text }) },
      state.routine && state.memoryKind !== "like" ? "Запомнили, план пересобран" : "Запомнили")) field.value = "";
  });
  // A tab left open overnight has to start a new day.
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden && state.today && state.today.day !== localDay()) {
      state.carePeriod = null;
      loadToday();
    }
  });
}
