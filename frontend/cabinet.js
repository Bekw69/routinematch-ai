/* The cabinet: wooden boards with products standing in care zones.
   Used for the plan, the shelf, the start screen, the shared profile and the picture to send. */

const ZONE_LABELS = {
  skincare: msg("Лицо"), haircare: msg("Волосы"), bodycare: msg("Тело"), oral: msg("Зубы"), nails: msg("Ногти"),
  hands_lips: msg("Руки и губы"), grooming: msg("Бритьё"), fragrance: msg("Парфюм"), makeup: msg("Макияж"),
};
const ZONE_ORDER = ["skincare", "oral", "haircare", "bodycare", "hands_lips", "nails", "fragrance", "makeup", "grooming"];

// Height of a product on the board, 1 = a litre bottle. Keeps a lip balm small next to a shampoo.
const STANDING_HEIGHT = {
  makeup_remover: 0.88, cleanser: 0.84, toner_exfoliant: 0.82, serum_treatment: 0.6, moisturizer: 0.56, sunscreen: 0.68,
  shampoo: 0.96, conditioner: 0.94, hair_treatment: 0.62, heat_protectant: 0.88, hair_styling: 0.9,
  body_cleanser: 0.97, bath_tools: 0.62, body_moisturizer: 0.97, deodorant: 0.66, body_treatment: 0.58,
  lip_balm: 0.5, hand_cream: 0.7, foot_care: 0.7, razor: 0.74, hair_removal: 0.76, shaving_prep: 0.8, aftershave: 0.68, beard_care: 0.6,
  fragrance: 0.66, base_makeup: 0.6, brow_lash: 0.62, lip_makeup: 0.5,
  toothpaste: 0.78, toothbrush: 0.9, dental_floss: 0.42, mouthwash: 0.88,
  nail_care: 0.5, nail_polish: 0.48, nail_polish_remover: 0.74,
};
function standingHeight(item) {
  const base = STANDING_HEIGHT[item.category || item.slot] || 0.8;
  const size = Number(item.size_ml) || 0;
  return size >= 700 ? Math.min(1, base * 1.04) : size > 0 && size <= 30 ? base * 0.94 : base;
}

// Labels have to fit a price tag on a phone.
const TAG_LABELS = {
  cleanser: msg("Умывание"), moisturizer: msg("Крем для лица"), sunscreen: msg("Защита SPF"), toner_exfoliant: msg("Тонер"), serum_treatment: msg("Сыворотка"),
  hair_treatment: msg("Маска"), hair_styling: msg("Укладка"), body_cleanser: msg("Гель для душа"), body_moisturizer: msg("Крем для тела"), bath_tools: msg("Мочалка"),
  body_treatment: msg("Скраб"), foot_care: msg("Крем для ног"), razor: msg("Станок"), hair_removal: msg("Депиляция"), shaving_prep: msg("Для бритья"), aftershave: msg("После бритья"), beard_care: msg("Для бороды"),
  base_makeup: msg("Тон"), brow_lash: msg("Тушь"), lip_makeup: msg("Для губ"), nail_care: msg("Для ногтей"),
};
const tagLabel = (category) => (TAG_LABELS[category] ? t(TAG_LABELS[category]) : slotLabel(category));

// Where each drawing starts inside its 150-high canvas. Cropping there makes heights comparable with photos.
const DRAWING_TOP = {
  tube: 22, pump: 14, bottle: 12, tottle: 14, jar: 80, dropper: 21, cylinder: 16, spray: 16, can: 16, rollon: 56, stick: 66, perfume: 56,
  lipstick: 56, mascara: 30, foundation: 44, sunscreen: 32, sponge: 30, toothpaste: 14, toothbrush: 10, floss: 92, polish: 39, razor: 14,
};
function renderStandingPicture(item) {
  const top = DRAWING_TOP[packShape(item)] || 0;
  return renderPack(item, true).replace('viewBox="0 0 100 150"', `viewBox="0 ${top} 100 ${150 - top}" preserveAspectRatio="xMidYMax meet"`);
}

const phoneWidth = window.matchMedia("(max-width: 768px)");
const boardColumns = () => (phoneWidth.matches ? 3 : 6);

/* Split zones into boards. A long zone takes several boards, short zones share one. */
function layoutBoards(zones, columns) {
  const boards = [];
  const queue = [...zones];
  let free = 0;
  while (queue.length) {
    // Fill the rest of a board with the first zone that fits, otherwise start a new one.
    const fitting = queue.findIndex((zone) => zone.items.length <= free);
    const [zone] = queue.splice(Math.max(0, fitting), 1);
    for (let start = 0; start < zone.items.length; start += columns) {
      const part = { ...zone, items: zone.items.slice(start, start + columns), continued: start > 0 };
      if (part.items.length > free) {
        boards.push([]);
        free = columns;
      }
      boards.at(-1).push(part);
      free -= part.items.length;
    }
  }
  for (const board of boards) {
    board.forEach((part) => { part.span = part.items.length; });
    board.at(-1).span += columns - board.reduce((sum, part) => sum + part.span, 0);
  }
  return boards;
}

/* items: [{domain, category|slot, name, tag, tagNote, key|href, order}] */
function groupByZone(items) {
  return ZONE_ORDER
    .map((domain) => ({ domain, title: t(ZONE_LABELS[domain]), items: items.filter((it) => it.domain === domain) }))
    .filter((zone) => zone.items.length);
}

function renderStandingItem(it) {
  if (it.add) {
    return `
      <li class="standing">
        <button type="button" class="stand stand-add" data-add-zone="${escapeHtml(it.domain)}" aria-label="${t("Добавить в раздел «{zone}»", { zone: escapeHtml(t(ZONE_LABELS[it.domain])) })}"><span aria-hidden="true">+</span></button>
        <span class="price-tag price-tag-empty"></span>
      </li>`;
  }
  const label = escapeHtml([it.name, it.tagNote].filter(Boolean).join(", "));
  const picture = renderStandingPicture(it);
  const stand = it.mark
    ? `<button type="button" class="stand" data-mark="${escapeHtml(it.mark)}" aria-pressed="${it.done}" aria-label="${escapeHtml(it.name)}" title="${escapeHtml(it.name)}">${picture}</button>`
    : it.key
    ? `<button type="button" class="stand" data-open-item="${escapeHtml(it.key)}" aria-label="${label}" title="${escapeHtml(it.name)}">${picture}</button>`
    : it.href
    ? `<a class="stand" href="${escapeHtml(it.href)}" target="_blank" rel="noopener noreferrer" aria-label="${label}" title="${escapeHtml(it.name)}">${picture}</a>`
    : `<span class="stand" title="${escapeHtml(it.name)}">${picture}</span>`;
  return `
    <li class="standing" style="--h:${standingHeight(it).toFixed(2)}">
      ${stand}
      <span class="price-tag ${it.done ? "price-tag-done" : ""}">
        <span>${it.order ? `${it.order}. ` : ""}${escapeHtml(it.tag)}</span>
        ${it.tagNote ? `<strong>${escapeHtml(it.tagNote)}</strong>` : ""}
      </span>
    </li>`;
}

function renderCabinet(zones) {
  if (!zones.length) return "";
  const boards = layoutBoards(zones, boardColumns());
  return `
    <div class="cabinet" style="--columns:${boardColumns()}">
      ${boards.map((board) => `
        <div class="board">
          ${board.map((part) => `
            <section class="zone" style="--span:${part.span}" ${part.title ? `aria-label="${escapeHtml(part.title)}"` : ""}>
              ${part.title && !part.continued ? `<h3 class="zone-title">${escapeHtml(part.title)}</h3>` : ""}
              <ul class="zone-items">${part.items.map(renderStandingItem).join("")}</ul>
            </section>`).join("")}
        </div>`).join("")}
    </div>`;
}

/* ---------- Picture to send ---------- */
function loadPicture(src) {
  return new Promise((resolve) => {
    const img = new Image();
    img.onload = () => resolve(img);
    img.onerror = () => resolve(null);
    img.src = src;
  });
}

async function productPicture(item) {
  const product = state.catalog.find((p) => p.id === item.product_id) || item;
  if (product.image_url) return loadPicture(product.image_url);
  // Drawn packaging gets its colours inlined, a separate image cannot see the page styles.
  const holder = document.createElement("div");
  holder.innerHTML = renderPack(item);
  holder.className = "sr-only";
  document.body.append(holder);
  const svg = holder.querySelector("svg");
  svg.querySelectorAll("*").forEach((el) => {
    const css = getComputedStyle(el);
    el.setAttribute("fill", el.classList.contains("s") ? "url(#pack-shade)" : css.fill);
    el.setAttribute("stroke", css.stroke);
    el.setAttribute("stroke-width", css.strokeWidth);
    el.setAttribute("opacity", css.opacity);
    el.removeAttribute("class");
  });
  svg.setAttribute("xmlns", "http://www.w3.org/2000/svg");
  // Crop the empty space above short packs, so they are measured by what is drawn.
  const box = svg.getBBox();
  svg.setAttribute("viewBox", `${box.x} ${box.y} ${box.width} ${box.height}`);
  svg.setAttribute("width", String(Math.round(box.width * 6)));
  svg.setAttribute("height", String(Math.round(box.height * 6)));
  svg.prepend(document.getElementById("pack-shade").closest("defs").cloneNode(true));
  const source = new XMLSerializer().serializeToString(svg);
  holder.remove();
  return loadPicture(`data:image/svg+xml;charset=utf-8,${encodeURIComponent(source)}`);
}

function fitText(ctx, text, width) {
  if (ctx.measureText(text).width <= width) return text;
  let cut = text;
  while (cut.length > 1 && ctx.measureText(`${cut}…`).width > width) cut = cut.slice(0, -1);
  return `${cut.trimEnd()}…`;
}

async function drawShelfPicture({ title, subtitle, zones }) {
  const columns = 5;
  const margin = 60;
  const width = 1080;
  const cell = (width - margin * 2) / columns;
  const wall = 290;
  const plank = 76;
  const boards = layoutBoards(zones, columns);
  const top = subtitle ? 210 : 160;
  const height = top + boards.length * (wall + plank) + 120;
  await Promise.all(["600 60px Onest", "400 28px Onest", "500 20px Onest"].map((font) => document.fonts.load(font, "Аа")));

  const canvas = document.createElement("canvas");
  canvas.width = width;
  canvas.height = height;
  const ctx = canvas.getContext("2d");
  ctx.fillStyle = "#fff";
  ctx.fillRect(0, 0, width, height);
  ctx.fillStyle = "#000";
  ctx.font = "600 60px Onest";
  ctx.fillText(fitText(ctx, title, width - margin * 2), margin, 110);
  if (subtitle) {
    ctx.fillStyle = "#666";
    ctx.font = "400 28px Onest";
    ctx.fillText(fitText(ctx, subtitle, width - margin * 2), margin, 160);
  }

  for (const [row, board] of boards.entries()) {
    const y = top + row * (wall + plank);
    const back = ctx.createLinearGradient(0, y, 0, y + wall);
    back.addColorStop(0, "#e3ded6");
    back.addColorStop(0.16, "#f3f0eb");
    back.addColorStop(1, "#faf8f5");
    ctx.fillStyle = back;
    ctx.fillRect(margin, y, width - margin * 2, wall);
    const wood = ctx.createLinearGradient(0, y + wall, 0, y + wall + plank);
    wood.addColorStop(0, "#ecd2ae");
    wood.addColorStop(0.2, "#e6c79d");
    wood.addColorStop(0.22, "#d2a673");
    wood.addColorStop(1, "#c3935d");
    ctx.fillStyle = wood;
    ctx.fillRect(margin - 14, y + wall, width - margin * 2 + 28, plank);

    let column = 0;
    for (const part of board) {
      const x = margin + column * cell;
      if (column) {
        ctx.fillStyle = "#d2a673";
        ctx.fillRect(x - 5, y, 10, wall);
      }
      if (part.title && !part.continued) {
        ctx.fillStyle = "#5c4a33";
        ctx.font = "600 24px Onest";
        ctx.fillText(fitText(ctx, part.title, part.span * cell - 36), x + 18, y + 42);
      }
      for (const [i, item] of part.items.entries()) {
        const centre = x + (i + 0.5) * cell;
        const picture = await productPicture(item);
        if (picture) {
          const limit = (wall - 66) * standingHeight(item);
          const scale = Math.min(limit / picture.naturalHeight, (cell - 34) / picture.naturalWidth);
          const w = picture.naturalWidth * scale;
          const h = picture.naturalHeight * scale;
          ctx.fillStyle = "rgb(70 45 15 / 0.22)";
          ctx.beginPath();
          ctx.ellipse(centre, y + wall + 8, w * 0.52, 6, 0, 0, Math.PI * 2);
          ctx.fill();
          ctx.globalCompositeOperation = "multiply"; // white photo backgrounds melt into the wall
          ctx.drawImage(picture, centre - w / 2, y + wall + 8 - h, w, h);
          ctx.globalCompositeOperation = "source-over";
        }
        ctx.fillStyle = "#fffdf8";
        ctx.fillRect(centre - cell / 2 + 10, y + wall + 24, cell - 20, 40);
        ctx.fillStyle = "#000";
        ctx.font = "500 18px Onest";
        ctx.textAlign = "center";
        ctx.fillText(fitText(ctx, item.tag, cell - 34), centre, y + wall + 50);
        ctx.textAlign = "left";
      }
      column += part.span;
    }
  }
  ctx.fillStyle = "#666";
  ctx.font = "400 26px Onest";
  ctx.fillText("MySelfCare", margin, height - 50);
  return new Promise((resolve) => canvas.toBlob(resolve, "image/png"));
}
