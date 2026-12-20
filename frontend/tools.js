/* Whose products to show, photo and barcode, ingredient list, prices in stores, weather and the skin diary. */

/* ---------- Women's, men's or all ---------- */
const AUDIENCES = [["female", "Женские и унисекс"], ["male", "Мужские и унисекс"], ["unspecified", "Все"]];
const FOCUS_LABELS = { feminine: "Женское", masculine: "Мужское", unisex: "Унисекс" };
const audienceOf = (gender) => (["female", "male"].includes(gender) ? gender : "unspecified");
const currentAudience = () => audienceOf(state.profile?.gender || { female: "female", male: "male" }[state.account?.gender_profile]);

function renderAudience(host, selected, onChange) {
  host.innerHTML = AUDIENCES.map(([id, name]) =>
    `<button type="button" class="chip ${id === selected ? "selected" : ""}" aria-pressed="${id === selected}" data-audience="${id}">${name}</button>`).join("");
  host.querySelectorAll("button").forEach((btn) => btn.addEventListener("click", () => {
    if (btn.dataset.audience === selected) return;
    onChange(btn.dataset.audience);
    host.querySelector(`[data-audience="${btn.dataset.audience}"]`)?.focus();
  }));
}

async function saveAudience(gender) {
  const hadPlan = Boolean(state.routine);
  await changeMemory("/api/workspace/audience", { method: "PUT", body: JSON.stringify({ gender }) },
    hadPlan ? `План пересобран: ${AUDIENCES.find(([id]) => id === gender)[1].toLowerCase()}` : "Сохранено");
}

/* ---------- Photos: shrink in the browser before sending ---------- */
async function shrinkPhoto(file, side, quality = 0.82) {
  const bitmap = await createImageBitmap(file, { imageOrientation: "from-image" });
  const scale = Math.min(1, side / Math.max(bitmap.width, bitmap.height));
  const canvas = document.createElement("canvas");
  canvas.width = Math.round(bitmap.width * scale);
  canvas.height = Math.round(bitmap.height * scale);
  canvas.getContext("2d").drawImage(bitmap, 0, 0, canvas.width, canvas.height);
  return canvas.toDataURL("image/jpeg", quality);
}

/* ---------- Scan ---------- */
let scannedIngredients = "";
async function scanProduct({ file = null, code = null }) {
  const status = document.getElementById("scan-status");
  status.className = "muted";
  status.textContent = file ? "Читаем фото, это может занять до минуты…" : "Ищем по штрихкоду…";
  scannedIngredients = "";
  try {
    const image = file ? await shrinkPhoto(file, 1600) : null;
    const res = await api("/api/scan", { method: "POST", body: JSON.stringify({ image, code }) });
    if (!res.found) {
      status.innerHTML = `${escapeHtml(res.message)} Введите название сверху вручную.${res.vision_hint
        ? `<br />Чтобы читать название с упаковки, один раз выполните в терминале <code>${escapeHtml(res.vision_hint)}</code> (3,2 ГБ).` : ""}`;
      return;
    }
    status.textContent = `${res.source === "barcode" ? "Найдено по штрихкоду" : "Прочитано с упаковки"}: ${res.name}. Проверьте перед добавлением.`;
    scannedIngredients = res.ingredients;
    document.getElementById("add-search-input").value = res.name;
    await checkTypedProduct();
  } catch (err) {
    status.className = "danger-text";
    status.textContent = err instanceof DOMException ? "Не удалось открыть фото. Попробуйте JPEG или PNG." : err.message;
  }
}

/* ---------- Ingredient list ---------- */
let compositionItem = null;
function openComposition(item = null, text = "") {
  compositionItem = item;
  document.getElementById("composition-name").textContent = item ? item.name : "";
  document.getElementById("composition-text").value = text;
  document.getElementById("composition-result").innerHTML = "";
  openModal("composition-modal");
  if (text) explainComposition();
  else document.getElementById("composition-text").focus();
}

async function explainComposition(event) {
  event?.preventDefault();
  const host = document.getElementById("composition-result");
  const text = document.getElementById("composition-text").value.trim();
  if (text.length < 3) return;
  try {
    const r = await api("/api/composition", { method: "POST", body: JSON.stringify({ text, shelf_item_id: compositionItem?.id || null }) });
    if (!r.recognized) {
      host.innerHTML = '<p class="alert alert-warning">Не узнали ни одного компонента. Спишите список после слова Ingredients, через запятую.</p>';
      return;
    }
    host.innerHTML = `
      ${r.alerts.map((a) => `<p class="alert ${a.level === "danger" ? "alert-danger" : "alert-warning"}">${escapeHtml(a.text)}</p>`).join("")}
      <p class="muted">Узнали ${r.recognized} из ${r.total}. Чем раньше компонент в списке, тем его обычно больше.</p>
      ${r.groups.map((g) => `
        <section class="inci-group"><h3>${escapeHtml(g.title)}</h3>
          <dl>${g.items.map((i) => `<div><dt>${escapeHtml(capitalize(i.title))} <span>${escapeHtml(i.names.join(", "))}</span></dt><dd>${escapeHtml(i.why)}</dd></div>`).join("")}</dl>
        </section>`).join("")}
      ${r.unknown.length ? `<details class="fold"><summary>Не узнали: ${r.unknown.length}</summary><p class="muted">${escapeHtml(r.unknown.join(", "))}</p></details>` : ""}
      <p class="price-note">Это справка, а не медицинская рекомендация.${r.saved ? " Состав сохранён, теперь он участвует в проверке сочетаний." : ""}</p>`;
    if (r.saved) reloadWorkspace();
  } catch (err) {
    host.innerHTML = `<p class="alert alert-danger">${escapeHtml(err.message)}</p>`;
  }
}

/* ---------- Prices in stores ---------- */
let priceSubject = null;
async function openPrices(subject) {
  priceSubject = subject;
  document.getElementById("prices-table").innerHTML = '<p class="muted">Загружаем…</p>';
  document.getElementById("price-form").reset();
  openModal("prices-modal");
  try {
    renderPrices(await api(`/api/prices?${new URLSearchParams(subject)}`));
  } catch (err) {
    document.getElementById("prices-table").innerHTML = `<p class="alert alert-danger">${escapeHtml(err.message)}</p>`;
  }
}

function renderPrices(data) {
  document.getElementById("prices-name").textContent = data.name;
  const note = (r) => r.source === "catalog" ? "Ориентир каталога" : `${r.source === "purchase" ? "Вы купили" : "Вы видели"} ${dayText(r.seen_on)}`;
  const best = data.rows[0]?.price_usd;
  const gap = data.rows.length > 1 ? data.rows.at(-1).price_usd - best : 0;
  const host = document.getElementById("prices-table");
  host.innerHTML = (data.rows.map((r) => `
    <div class="pick-row">
      <div class="pick-row-info"><strong>${escapeHtml(r.store || "Магазин не указан")}</strong><span>${note(r)}</span></div>
      <span class="item-price">${formatMoneyFromUsd(r.price_usd)}</span>
      ${r.id ? `<button type="button" class="icon-close" data-drop-price="${r.id}" aria-label="Удалить цену ${escapeHtml(r.store)}">&times;</button>` : '<span class="icon-space"></span>'}
    </div>`).join("") || '<p class="muted">Цен пока нет.</p>')
    + (gap > 0.01 ? `<p class="price-best">Дешевле всего: <strong>${escapeHtml(data.rows[0].store || "прошлая покупка")}</strong>, разница до ${formatMoneyFromUsd(gap)}</p>` : "");
  document.getElementById("price-links").innerHTML = data.links.map((l) =>
    `<a class="chip" href="${escapeHtml(l.url)}" target="_blank" rel="noopener noreferrer">${escapeHtml(l.store)}</a>`).join("");
  document.getElementById("price-store").innerHTML = [...data.links.map((l) => l.store), "Другой магазин"].map((s) => `<option>${escapeHtml(s)}</option>`).join("");
  host.querySelectorAll("[data-drop-price]").forEach((btn) => btn.addEventListener("click", async () => {
    try {
      await api(`/api/prices/${btn.dataset.dropPrice}`, { method: "DELETE" });
      renderPrices(await api(`/api/prices?${new URLSearchParams(priceSubject)}`));
    } catch (err) { showToast(err.message); }
  }));
}

async function savePrice(event) {
  event.preventDefault();
  const value = document.getElementById("price-value");
  try {
    renderPrices(await api("/api/prices", {
      method: "POST",
      body: JSON.stringify({
        ...priceSubject,
        store: document.getElementById("price-store").value,
        price_usd: value.valueAsNumber / (state.currency === "KZT" ? state.kztRate : 1),
        seen_on: localDay(),
      }),
    }));
    value.value = "";
  } catch (err) { showToast(err.message); }
}

/* ---------- Weather ---------- */
async function loadWeather() {
  const host = document.getElementById("today-weather");
  const picker = `<select id="city-select" aria-label="Ваш город"><option value="">Выберите город</option>${state.metadata.cities
    .map((c) => `<option value="${c.id}" ${c.id === state.city ? "selected" : ""}>${escapeHtml(c.label)}</option>`).join("")}</select>`;
  const draw = (text, tips = []) => {
    host.innerHTML = `<div class="weather-line">${picker}<span>${escapeHtml(text)}</span></div>${tips.map((t) => `<p>${escapeHtml(t)}</p>`).join("")}`;
    host.querySelector("select").addEventListener("change", async (event) => {
      try {
        state.city = (await api("/api/workspace/city", { method: "PUT", body: JSON.stringify({ city: event.target.value || null }) })).city;
        loadWeather();
      } catch (err) { showToast(err.message); }
    });
  };
  if (!state.city) return draw("и получите совет по погоде");
  const city = state.city;
  try {
    const w = await api("/api/weather");
    if (city !== state.city) return;
    if (!w.values) return draw("Погода сейчас недоступна");
    const t = Math.round(w.values.temperature);
    draw(`${t > 0 ? "+" : t < 0 ? "−" : ""}${Math.abs(t)}°, влажность ${Math.round(w.values.humidity)}%, УФ-индекс ${Math.round(w.values.uv)}`, w.tips);
  } catch { draw("Погода сейчас недоступна"); }
}

/* ---------- Skin diary ---------- */
const DIARY_TAGS = [["calm", "Спокойная"], ["dry", "Сухость"], ["oily", "Жирный блеск"], ["breakouts", "Высыпания"], ["redness", "Покраснение"], ["itch", "Зуд"]];
const tagName = (id) => DIARY_TAGS.find(([key]) => key === id)?.[1] || id;
let diary = [];
let diaryDraft = { tags: [], file: null };

async function loadDiary() {
  try {
    diary = (await api("/api/diary")).entries;
    renderDiary();
  } catch (err) { showToast(err.message); }
}

function renderDiary() {
  const host = document.getElementById("diary-list");
  const photos = diary.filter((e) => e.has_photo);
  document.getElementById("diary-compare-btn").classList.toggle("hidden", photos.length < 2);
  const recent = diary.filter((e) => (dayOf(localDay()) - dayOf(e.day)) / 864e5 <= 14);
  const worry = recent.filter((e) => e.tags.some((t) => ["redness", "itch"].includes(t))).length >= 3;
  const wasOpen = host.querySelector("details")?.open;
  const row = (e) => {
    const reacted = e.tags.some((t) => ["breakouts", "redness", "itch"].includes(t));
    return `
      <div class="diary-row ${e.thumb ? "" : "no-photo"}">
        ${e.thumb ? `<button type="button" class="diary-thumb" data-photo="${e.id}" aria-label="Открыть фото ${dayText(e.day)}"><img src="${e.thumb}" alt="" /></button>` : ""}
        <div>
          <strong>${dayText(e.day)}</strong>
          ${e.tags.length ? `<span>${e.tags.map(tagName).join(", ")}</span>` : ""}
          ${e.note ? `<p>${escapeHtml(e.note)}</p>` : ""}
          ${reacted && e.new_products.length ? `<p class="muted">За две недели до этого вы открыли: ${escapeHtml(e.new_products.join(", "))}</p>` : ""}
        </div>
        <button type="button" class="icon-close" data-drop-entry="${e.id}" aria-label="Удалить запись ${dayText(e.day)}">&times;</button>
      </div>`;
  };
  host.innerHTML = `
    ${worry ? '<p class="alert alert-warning">Покраснение или зуд повторяются уже несколько раз. Стоит показаться дерматологу.</p>' : ""}
    ${diary.slice(0, 3).map(row).join("") || '<p class="muted">Отмечайте состояние кожи раз в несколько дней. Через месяц будет видно, что помогает.</p>'}
    ${diary.length > 3 ? `<details class="fold" ${wasOpen ? "open" : ""}><summary>Все записи</summary>${diary.slice(3).map(row).join("")}</details>` : ""}`;
  host.querySelectorAll("[data-drop-entry]").forEach((btn) => btn.addEventListener("click", async () => {
    if (!confirm("Удалить запись? Вернуть её будет нельзя.")) return;
    try {
      diary = (await api(`/api/diary/${btn.dataset.dropEntry}`, { method: "DELETE" })).entries;
      renderDiary();
    } catch (err) { showToast(err.message); }
  }));
  host.querySelectorAll("[data-photo]").forEach((btn) => btn.addEventListener("click", () => openPhotos([btn.dataset.photo])));
}

function openDiaryForm() {
  diaryDraft = { tags: [], file: null };
  document.getElementById("diary-form").reset();
  const day = document.getElementById("diary-day");
  day.value = day.max = localDay();
  document.getElementById("diary-photo-name").textContent = "";
  renderDiaryTags();
  openModal("diary-modal");
}

function renderDiaryTags() {
  const host = document.getElementById("diary-tags");
  host.innerHTML = DIARY_TAGS.map(([id, name]) => `<button type="button" class="chip ${diaryDraft.tags.includes(id) ? "selected" : ""}" aria-pressed="${diaryDraft.tags.includes(id)}" data-tag="${id}">${name}</button>`).join("");
  host.querySelectorAll("button").forEach((btn) => btn.addEventListener("click", () => {
    const id = btn.dataset.tag;
    toggleInArray(diaryDraft.tags, id);
    if (id === "calm") diaryDraft.tags = diaryDraft.tags.filter((t) => t === "calm");
    else diaryDraft.tags = diaryDraft.tags.filter((t) => t !== "calm");
    renderDiaryTags();
    host.querySelector(`[data-tag=${id}]`).focus();
  }));
}

async function saveDiary(event) {
  event.preventDefault();
  const button = event.submitter;
  const note = document.getElementById("diary-note").value.trim();
  if (!diaryDraft.tags.length && !note && !diaryDraft.file) return showToast("Выберите состояние, напишите заметку или добавьте фото");
  button.disabled = true;
  try {
    const { file, tags } = diaryDraft;
    diary = (await api("/api/diary", {
      method: "POST",
      body: JSON.stringify({
        day: document.getElementById("diary-day").value, tags, note,
        photo: file ? await shrinkPhoto(file, 900, 0.8) : null,
        thumb: file ? await shrinkPhoto(file, 160, 0.75) : null,
      }),
    })).entries;
    closeModal("diary-modal");
    renderDiary();
    showToast("Запись сохранена");
  } catch (err) {
    showToast(err instanceof DOMException ? "Не удалось открыть фото. Попробуйте JPEG или PNG." : err.message);
  } finally { button.disabled = false; }
}

async function openPhotos(ids) {
  const photos = diary.filter((e) => e.has_photo);
  const host = document.getElementById("photos-body");
  document.getElementById("photos-title").textContent = ids.length > 1 ? "Сравнить фото" : "Фото";
  host.innerHTML = '<p class="muted">Загружаем…</p>';
  if (document.getElementById("photos-modal").classList.contains("hidden")) openModal("photos-modal");
  try {
    const loaded = await Promise.all(ids.map((id) => api(`/api/diary/${id}/photo`)));
    host.className = ids.length > 1 ? "photo-pair" : "";
    host.innerHTML = ids.map((id, i) => `
      <figure>
        ${ids.length > 1 ? `<select aria-label="${i ? "Второе" : "Первое"} фото">${photos.map((p) => `<option value="${p.id}" ${p.id === id ? "selected" : ""}>${dayText(p.day)}</option>`).join("")}</select>` : `<figcaption>${dayText(photos.find((p) => p.id === id).day)}</figcaption>`}
        <img src="${loaded[i].photo}" alt="Фото кожи, ${dayText(photos.find((p) => p.id === id).day)}" />
      </figure>`).join("");
    host.querySelectorAll("select").forEach((select, i) => select.addEventListener("change", () => openPhotos(ids.map((id, j) => (i === j ? select.value : id)))));
  } catch (err) { host.innerHTML = `<p class="alert alert-danger">${escapeHtml(err.message)}</p>`; }
}

function bindToolEvents() {
  const pickPhoto = (inputId, handle) => document.getElementById(inputId).addEventListener("change", (event) => {
    const [file] = event.target.files;
    if (file) handle(file);
    event.target.value = "";
  });
  document.getElementById("scan-btn").addEventListener("click", () => document.getElementById("scan-file").click());
  pickPhoto("scan-file", (file) => scanProduct({ file }));
  document.getElementById("barcode-form").addEventListener("submit", (event) => {
    event.preventDefault();
    const code = document.getElementById("barcode-input").value.replace(/\D/g, "");
    if (code) scanProduct({ code });
  });
  document.getElementById("composition-form").addEventListener("submit", explainComposition);
  document.getElementById("price-form").addEventListener("submit", savePrice);
  document.getElementById("diary-add-btn").addEventListener("click", openDiaryForm);
  document.getElementById("diary-form").addEventListener("submit", saveDiary);
  document.getElementById("diary-photo-btn").addEventListener("click", () => document.getElementById("diary-file").click());
  pickPhoto("diary-file", (file) => {
    diaryDraft.file = file;
    document.getElementById("diary-photo-name").textContent = file.name;
  });
  document.getElementById("diary-compare-btn").addEventListener("click", () => {
    const photos = diary.filter((e) => e.has_photo);
    openPhotos([photos.at(-1).id, photos[0].id]);
  });
}
