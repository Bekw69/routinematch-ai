/* Today: what to use now, what runs out, what was spent. Also the purchase and analogue dialogs and the memory list. */

const PERIOD_TABS = [["am", msg("Утро")], ["pm", msg("Вечер")], ["any", msg("Когда нужно")]];
const MEMORY_KINDS = [["allergy", msg("Аллергия")], ["dislike", msg("Не люблю")], ["like", msg("Люблю")]];

// The calendar day on the user's clock, not in UTC.
function localDay(date = new Date()) {
  return [date.getFullYear(), date.getMonth() + 1, date.getDate()].map((n) => String(n).padStart(2, "0")).join("-");
}
const dayOf = (iso) => new Date(`${iso}T00:00:00`);
const dayText = (iso) => formatDate(dayOf(iso), { day: "numeric", month: "long" });
const daysText = (n) => t("{n} {n|день|дня|дней}", { n });
const shelfItem = (id) => state.shelf.find((it) => it.id === id);
const endOf = (id) => state.today?.ends.find((e) => e.item_id === id);
const allergies = () => (state.memories || []).filter((m) => m.kind === "allergy");
const blockReason = (productId) =>
  (state.memories || []).find((m) => m.kind !== "like" && m.product_ids.includes(productId))?.text || "";

function homeView() {
  return "home";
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
    formatDate(dayOf(data.day), { weekday: "long", day: "numeric", month: "long" }));
  const filled = PERIOD_TABS.filter(([id]) => data.periods[id].length);
  document.getElementById("today-empty").classList.toggle("hidden", Boolean(filled.length));
  document.getElementById("today-care").classList.toggle("hidden", !filled.length);
  document.getElementById("today-empty-btn").textContent = state.routine ? t("Открыть план") : t("Подобрать уход");
  if (filled.length) renderCare(filled);
  renderWeek();
  renderEnds();
  renderSpending();

  const flagged = state.shelf.filter((it) => it.status === "using" && it.allergy_hits?.length);
  document.getElementById("today-alerts").innerHTML = flagged.map((it) =>
    `<p class="alert alert-danger">${t("Проверьте «{name}»: в составе или названии есть «{list}» из вашего списка аллергий.", { name: escapeHtml(it.name), list: escapeHtml(it.allergy_hits.join(", ")) })}</p>`).join("");
}

function renderCare(filled) {
  if (!filled.some(([id]) => id === state.carePeriod)) {
    const now = new Date().getHours() < 15 ? "am" : "pm";
    state.carePeriod = (filled.find(([id]) => id === now) || filled[0])[0];
  }
  const tabs = document.getElementById("today-tabs");
  tabs.innerHTML = filled.map(([id, name]) =>
    `<button type="button" class="pill ${id === state.carePeriod ? "active" : ""}" aria-pressed="${id === state.carePeriod}" data-period="${id}">${t(name)}</button>`).join("");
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
             tagNote: row.done ? t("Готово") : row.weekly ? weeklyNote(it.usage_time) : "" };
  });
  const host = document.getElementById("today-cabinet");
  host.innerHTML = renderCabinet(period === "any" ? groupByZone(cards) : [{ domain: "", title: "", items: cards }]);
  host.querySelectorAll("[data-mark]").forEach((btn) => btn.addEventListener("click", () => saveMark(btn)));

  document.getElementById("today-progress").textContent = period === "any"
    ? t("Отмечайте, когда пользуетесь. На серию дней это не влияет.")
    : left ? t("Осталось {left} из {length}. Нажмите на средство, когда нанесли.", { left, length: daily.length })
    : daily.length ? t(period === "am" ? msg("Утро готово.") : msg("Вечер готов.")) : t("Эти средства нужны не каждый день.");
  document.getElementById("today-all-btn").classList.toggle("hidden", period === "any" || !left);
}

const weeklyNote = (usage) => t("{times} в нед.", { times: String(usage).match(/\d(?:[–-]\d)?/)?.[0] || "" });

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
    if (state.today.streak > before) showToast(t("{streak} подряд", { streak: daysText(state.today.streak) }));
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
    `<td><span class="week-dot ${d[key] ? "on" : ""}"><span class="sr-only">${name} ${dayText(d.day)}: ${d[key] ? t("готово") : t("не отмечено")}</span></span></td>`).join("");
  box.innerHTML = `
    <p class="week-streak">${streak ? t("{streak} подряд", { streak: daysText(streak) }) : t("Серия начнётся с первого отмеченного утра или вечера")}</p>
    <table class="week">
      <thead><tr><td></td>${week.map((d, i) => `<th scope="col" class="${i === 6 ? "now" : ""}">${formatDate(dayOf(d.day), { weekday: "short" })}</th>`).join("")}</tr></thead>
      <tbody>
        <tr><th scope="row">${t("Утро")}</th>${cells("am", t("Утро"))}</tr>
        <tr><th scope="row">${t("Вечер")}</th>${cells("pm", t("Вечер"))}</tr>
      </tbody>
    </table>`;
}

/* ---------- Running out ---------- */
function endText(end) {
  if (!end || end.missing) return "";
  if (!end.days_left) return end.reason === "pao" ? t("Срок после открытия вышел") : end.replace ? t("Пора заменить") : t("По расчёту уже закончилось");
  const phrase = end.reason === "pao" ? msg("Хранить ещё {n} {n|день|дня|дней}, до {day}")
    : end.replace ? msg("Заменить через {n} {n|день|дня|дней}, до {day}") : msg("Хватит ещё на {n} {n|день|дня|дней}, до {day}");
  return t(phrase, { n: end.days_left, day: dayText(end.ends_on) });
}

function renderEndCard(end) {
  const it = shelfItem(end.item_id);
  const ask = end.missing === "opened_date"
    ? `<label class="end-card-ask"><span>${t("Когда открыли?")}</span><input type="date" max="${localDay()}" data-opened="${it.id}" /></label>`
    : end.missing === "supply"
    ? `<button type="button" class="btn-secondary btn-sm" data-shelf-edit="${it.id}">${t("Указать, на сколько хватает")}</button>` : "";
  const actions = ask || (end.days_left <= state.today.soon_days ? `
      <div class="end-card-btns">
        ${end.analog_saving_usd ? `<button type="button" class="btn-secondary btn-sm" data-analogs="${it.id}">${t("Найти дешевле")}</button>` : ""}
        <button type="button" class="btn-ghost btn-sm" data-bought="${it.id}">${t("Куплено снова")}</button>
      </div>` : "");
  return `
    <article class="end-card">
      <div class="end-card-art tone-${escapeHtml(it.domain || "skincare")}">
        ${renderPack(it)}
      </div>
      <div class="end-card-body">
        <strong class="end-card-title" title="${escapeHtml(it.name)}">${escapeHtml(it.name)}</strong>
        <span class="end-card-meta">${escapeHtml(endText(end) || slotLabel(it.category))}</span>
        ${end.missing ? "" : `<span class="end-bar" aria-hidden="true"><i class="${end.days_left <= 7 ? "low" : ""}" style="width:${Math.max(2, end.share_left * 100)}%"></i></span>`}
      </div>
      ${actions ? `<div class="end-card-foot">${actions}</div>` : ""}
    </article>`;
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
    ${soon.length
      ? renderHorizontalSlider(soon.map(renderEndCard).join(""), t("Скоро закончится"))
      : `<p class="muted">${unknown === ends.length ? t("Укажите, когда открыли средства, и приложение подскажет, когда они закончатся.") : t("В ближайшие три недели ничего не закончится.")}</p>`}
    ${later.length ? `<details class="fold" ${wasOpen || unknown === ends.length ? "open" : ""}>
      <summary>${unknown && unknown < later.length ? t("Остальные средства, без даты {unknown}", { unknown }) : unknown ? t("Указать дату открытия") : t("Остальные средства")}</summary>
      ${renderHorizontalSlider(later.map(renderEndCard).join(""), t("Остальные средства"))}
    </details>` : ""}`;
  host.querySelectorAll("[data-opened]").forEach((field) => field.addEventListener("change", async () => {
    if (!field.value || field.value > localDay()) return;
    try {
      await api(`/api/shelf/${field.dataset.opened}`, { method: "PATCH", body: JSON.stringify({ opened_date: field.value }) });
      await reloadWorkspace();
    } catch (err) { showToast(err.message); }
  }));
  bindShelfActions(host);
  bindHorizontalSliders(host);
}

/* ---------- Spending ---------- */
function renderSpending() {
  const s = state.today.spending;
  const host = document.getElementById("today-spending");
  const section = document.getElementById("today-spending-section");
  section.classList.toggle("hidden", !s.purchases.length && !state.shelf.length);
  const monthName = (key) => formatDate(dayOf(`${key}-01`), { month: "long" });
  const top = Math.max(...s.months.map((m) => m.total_usd), 0.01);
  const opened = (id) => (host.querySelector(id)?.open ? "open" : "");
  const purchasesOpen = opened("#spend-purchases"), howOpen = opened("#spend-how");
  host.innerHTML = `
    <p class="spend-total">${formatMoneyFromUsd(s.month_total_usd)} <span>${t("за {month}", { month: monthName(s.month) })}</span></p>
    ${s.months.length > 1 ? `
      <ol class="spend-bars">${s.months.map((m) => `
        <li class="${m.month === s.month ? "now" : ""}">
          <span class="spend-value">${m.total_usd ? formatMoneyFromUsd(m.total_usd) : "0"}</span>
          <i style="height:${Math.round((m.total_usd / top) * 96) + 2}px"></i>
          <span>${formatDate(dayOf(`${m.month}-01`), { month: "short" }).replace(".", "")}</span>
        </li>`).join("")}</ol>` : ""}
    ${s.estimate.counted ? `<p>${t("Уход по расчёту стоит примерно {money} в месяц", { money: `<strong>${formatMoneyFromUsd(s.estimate.total_usd)}</strong>` })}</p>` : ""}
    ${s.saved_usd ? `<p>${t("Замены сберегут по расчёту {money} за весь срок средств", { money: `<strong>${formatMoneyFromUsd(s.saved_usd)}</strong>` })}</p>` : ""}
    ${s.possible_saving_usd ? `<p class="muted">${t("Похожие средства дешевле могут экономить до {possibleSaving} в месяц.", { possibleSaving: formatMoneyFromUsd(s.possible_saving_usd) })} <button type="button" class="btn-link" id="show-savings">${t("Показать")}</button></p>` : ""}
    ${s.purchases.length ? `
      <details id="spend-purchases" class="fold" ${purchasesOpen}><summary>${t("Все покупки")}</summary>
        ${s.purchases.map((p) => `
          <div class="pick-row">
            <div class="pick-row-info"><strong>${escapeHtml(p.name)}</strong><span>${escapeHtml([dayText(p.purchased_on), p.store_name].filter(Boolean).join(", "))}</span></div>
            <span class="item-price">${formatMoneyFromUsd(p.price_usd)}</span>
            <button type="button" class="icon-close" data-drop-purchase="${p.id}" aria-label="${t("Удалить запись о покупке «{name}»", { name: escapeHtml(p.name) })}">&times;</button>
          </div>`).join("")}
      </details>` : `<p class="muted">${t("Нажимайте «Куплено» у средства в плане или на полке, и здесь появятся траты по месяцам.")}</p>`}
    <details id="spend-how" class="fold" ${howOpen}><summary>${t("Как это считается")}</summary>${renderHowCounted(s)}</details>`;
  host.querySelector("#show-savings")?.addEventListener("click", openSavings);
  host.querySelectorAll("[data-drop-purchase]").forEach((btn) => btn.addEventListener("click", async () => {
    try {
      await api(`/api/purchases/${btn.dataset.dropPurchase}`, { method: "DELETE" });
      await loadToday();
      showToast(t("Запись удалена, средство осталось на полке"));
    } catch (err) { showToast(err.message); }
  }));
}

/* Three sums are easy to mix up: what was paid, what care costs by estimate, and what could be saved. */
function renderHowCounted(s) {
  const it = state.shelf.find((i) => i.status === "using" && i.price_usd && i.estimated_days_supply);
  const example = it
    ? ` ${t("Например, «{name}»: {price} ÷ {days} × 30 = {result}.", { name: it.name, price: formatMoneyFromUsd(it.price_usd), days: it.estimated_days_supply, result: formatMoneyFromUsd((it.price_usd * 30) / it.estimated_days_supply) })}` : "";
  const skipped = s.estimate.skipped
    ? ` ${t("Не вошли {skipped} {skipped|средство|средства|средств} без цены или срока.", { skipped: s.estimate.skipped })}` : "";
  return renderFacts([
    [t("Расходы"), t("Покупки за месяц, которые вы отметили кнопкой «Куплено». Это настоящие траты по вашим ценам.")],
    [t("Уход в месяц"), t("Оценка для средств на полке: цена ÷ на сколько дней хватает × 30.") + example + skipped],
    [t("Экономия"), t("На сколько меньше стоил бы месяц, если заменить каждое средство самым выгодным из похожих. Это возможность, а не сбережённые деньги.")],
    [t("Цены"), t("Если вы не указали свою цену, берём ориентир каталога. Сегодня в магазине может быть иначе.") + ` ${rateNote()}`],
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
    showToast(saved ? t("Куплено. Экономия {saved}", { saved: formatMoneyFromUsd(saved) }) : t("Куплено, средство на полке"));
  } catch (err) {
    showToast(err.message);
  }
}

/* ---------- Cheaper analogues ---------- */
async function openAnalogs(shelfId) {
  const it = shelfItem(shelfId);
  const host = document.getElementById("analogs-list");
  document.getElementById("analogs-title").textContent = t("Похожее дешевле");
  host.innerHTML = `<p class="muted">${t("Ищем похожие средства…")}</p>`;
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
    ? t("Общее в составе: {list}", { list: a.shared_ingredients.slice(0, 3).map(tr).join(", ") })
    : a.shared_goals.length ? t("Та же задача: {list}", { list: a.shared_goals.slice(0, 2).map(tr).join(", ") }) : t("Тот же тип средства");
  host.innerHTML = `
    <p class="muted">${own ? t("Вместо «{name}», сейчас {money} в месяц.", { name: escapeHtml(it.name), money: formatMoneyFromUsd(own) }) : t("Вместо «{name}».", { name: escapeHtml(it.name) })}</p>
    ${!data.comparable ? `<p>${t("Чтобы сравнить, укажите цену и на сколько дней хватает средства.")}</p>`
      : !data.analogs.length ? `<p>${t("Дешевле и похоже ничего не нашлось.")}</p>`
      : data.analogs.map((a) => `
        <div class="alt-card">
          ${renderPackTile(a)}
          <div class="alt-main">
            ${a.product_url ? `<a class="alt-name" href="${escapeHtml(a.product_url)}" target="_blank" rel="noopener noreferrer" title="${t("Открыть в магазине")}">${escapeHtml(a.name)}</a>` : `<span class="alt-name">${escapeHtml(a.name)}</span>`}
            <span class="muted">${escapeHtml(because(a))}</span>
            <span><strong>${t("Экономия {monthlySaving} в месяц", { monthlySaving: formatMoneyFromUsd(a.monthly_saving_usd) })}</strong></span>
          </div>
          <span class="item-price">${formatMoneyFromUsd(a.price_usd)}</span>
          <div class="item-quick"><button type="button" class="btn-link" data-take="${escapeHtml(a.product_id)}">${t("Куплено")}</button></div>
        </div>`).join("") + `<p class="price-note">${t("Сначала самые похожие. Сравниваем известные компоненты, назначение и стоимость за месяц: цена ÷ дни × 30. Полный состав может отличаться.")} ${catalogPriceNote()}</p>`}`;
  host.querySelectorAll("[data-take]").forEach((btn) => btn.addEventListener("click", () => {
    const a = data.analogs.find((x) => x.product_id === btn.dataset.take);
    closeModal("analogs-modal");
    openPurchase({ productId: a.product_id, name: a.name, priceUsd: a.price_usd, replacesId: shelfId });
  }));
}

function openSavings() {
  const rows = state.today.ends.filter((e) => e.analog_saving_usd && shelfItem(e.item_id)).sort((a, b) => b.analog_saving_usd - a.analog_saving_usd);
  document.getElementById("analogs-title").textContent = t("Где можно сэкономить");
  const host = document.getElementById("analogs-list");
  host.innerHTML = rows.map((e) => {
    const it = shelfItem(e.item_id);
    return `
      <div class="end-row">
        ${renderPackTile(it)}
        <div class="end-main"><strong>${escapeHtml(it.name)}</strong><span class="muted">${t("До {analogSaving} в месяц", { analogSaving: formatMoneyFromUsd(e.analog_saving_usd) })}</span></div>
        <div class="end-actions"><button type="button" class="btn-secondary btn-sm" data-analogs="${it.id}">${t("Варианты")}</button></div>
      </div>`;
  }).join("") + `<p class="price-note">${t("Вместе до {possibleSaving} в месяц, если заменить всё. Это расчёт по ориентировочным ценам.", { possibleSaving: formatMoneyFromUsd(state.today.spending.possible_saving_usd) })}</p>`;
  host.querySelectorAll("[data-analogs]").forEach((btn) => btn.addEventListener("click", () => openAnalogs(btn.dataset.analogs)));
  openModal("analogs-modal");
}

/* ---------- Memory ---------- */
function renderMemories() {
  const list = document.getElementById("memory-list");
  const effect = (m) => {
    const n = m.product_ids.length;
    if (m.kind === "like") return t("Учитываем в подборе и ответах");
    if (n) return [t("Не предлагаем {n} {n|товар|товара|товаров}", { n }), m.recognized.map(tr).join(", ")].filter(Boolean).join(": ");
    return m.kind === "allergy" ? t("В каталоге не найдено, проверяйте состав на упаковке") : t("Учитываем в ответах ассистента");
  };
  list.innerHTML = state.memories.map((m) => `
    <div class="note-row">
      <div><span class="note-kind">${t(MEMORY_KINDS.find(([id]) => id === m.kind)[1])}</span><strong>${escapeHtml(m.text)}</strong><span class="note-effect">${escapeHtml(effect(m))}</span></div>
      <button type="button" class="icon-close" data-forget="${m.id}" aria-label="${t("Забыть «{text}»", { text: escapeHtml(m.text) })}">&times;</button>
    </div>`).join("") + (allergies().length
    ? `<p class="price-note">${t("В каталоге указаны только ключевые компоненты. При аллергии проверяйте полный состав на упаковке.")}</p>` : "");
  list.querySelectorAll("[data-forget]").forEach((btn) => btn.addEventListener("click", () => changeMemory(`/api/memories/${btn.dataset.forget}`, { method: "DELETE" }, t("Запись удалена"))));
  const kinds = document.getElementById("memory-kinds");
  state.memoryKind ||= "allergy";
  renderSegment(kinds, MEMORY_KINDS.map(([id, name]) => [id, t(name)]), state.memoryKind, (kind) => {
    state.memoryKind = kind;
    renderMemories();
  });
  document.getElementById("memory-text").placeholder = { allergy: t("Например, ниацинамид"), dislike: t("Например, ваниль"), like: t("Например, лёгкие текстуры") }[state.memoryKind];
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
      state.routine && state.memoryKind !== "like" ? t("Запомнили, план пересобран") : t("Запомнили"))) field.value = "";
  });
  // A tab left open overnight has to start a new day.
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden && state.today && state.today.day !== localDay()) {
      state.carePeriod = null;
      loadToday();
    }
  });
}
