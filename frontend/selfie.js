/* Skin tone from a selfie, and the phototype from the tone and one answer about the sun.
   The photo is read in this browser only: it is not sent anywhere and not kept.
   Tone is the ITA angle of skin colour (Chardon, 1991), from skin pixels in the middle of the picture. */

const TONES = [
  // [id, lowest ITA°]
  ["very_light", 55], ["light", 41], ["intermediate", 28], ["tan", 10], ["brown", -30], ["dark", -Infinity],
];
const TONE_LABELS = {
  very_light: msg("очень светлый"), light: msg("светлый"), intermediate: msg("средний"),
  tan: msg("смуглый"), brown: msg("тёмный"), dark: msg("очень тёмный"),
};
const TONE_SWATCH = {
  very_light: "#f3dccb", light: "#e8c3a5", intermediate: "#d2a07c", tan: "#b57e57", brown: "#7f5235", dark: "#4b2e1f",
};
const SUN_REACTIONS = [
  ["burns", msg("Сразу обгораю, почти не загораю")],
  ["burns_then_tans", msg("Сначала краснею, потом загораю")],
  ["rarely_burns", msg("Почти не обгораю, быстро загораю")],
];

function srgbToLab(r, g, b) {
  const lin = (c) => { c /= 255; return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4; };
  const [R, G, B] = [lin(r), lin(g), lin(b)];
  const f = (t) => (t > 216 / 24389 ? Math.cbrt(t) : (24389 / 27 * t + 16) / 116);
  const x = f((0.4124 * R + 0.3576 * G + 0.1805 * B) / 0.95047);
  const y = f(0.2126 * R + 0.7152 * G + 0.0722 * B);
  const z = f((0.0193 * R + 0.1192 * G + 0.9505 * B) / 1.08883);
  return [116 * y - 16, 500 * (x - y), 200 * (y - z)];
}

const median = (values) => {
  const sorted = [...values].sort((a, b) => a - b);
  return sorted[Math.floor(sorted.length / 2)];
};

/* RGBA pixels → { tone, ita } or { error: "no_skin" | "too_dark" | "too_bright" }.
   Only the oval in the middle is used: that is where the face is in a selfie. */
function skinToneFromPixels(data, width, height) {
  const L = [], B = [], lumas = [];
  let inside = 0;
  for (let y = 0; y < height; y++) {
    for (let x = 0; x < width; x++) {
      const dx = (x - width / 2) / (width * 0.3), dy = (y - height * 0.47) / (height * 0.36);
      if (dx * dx + dy * dy > 1) continue;
      const i = (y * width + x) * 4, r = data[i], g = data[i + 1], b = data[i + 2];
      const luma = 0.299 * r + 0.587 * g + 0.114 * b;
      inside++;
      lumas.push(luma);
      const cb = 128 - 0.168736 * r - 0.331264 * g + 0.5 * b, cr = 128 + 0.5 * r - 0.418688 * g - 0.081312 * b;
      // Usual skin range in YCbCr; very dark and burnt-out pixels are left out.
      if (cb < 77 || cb > 127 || cr < 133 || cr > 173 || luma < 35 || luma > 245) continue;
      const lab = srgbToLab(r, g, b);
      L.push(lab[0]);
      B.push(lab[2]);
    }
  }
  if (!inside) return { error: "no_skin" };
  // Exposure is judged by the light end of the frame, not the average, so dark skin in good light is not refused.
  lumas.sort((a, b) => a - b);
  if (lumas[Math.floor(lumas.length * 0.9)] < 50) return { error: "too_dark" };
  if (lumas[Math.floor(lumas.length * 0.5)] > 240) return { error: "too_bright" };
  if (L.length < inside * 0.15) return { error: "no_skin" };
  const ita = Math.atan2(median(L) - 50, Math.max(median(B), 0.1)) * 180 / Math.PI;
  return { tone: TONES.find(([, lowest]) => ita > lowest)[0], ita: Math.round(ita) };
}

/* The phototype from the tone and the answer. Without an answer it leans towards the type that burns faster. */
function phototypeFrom(tone, reaction) {
  const order = TONES.map(([id]) => id).indexOf(tone);
  if (!reaction) return { phototype: [1, 2, 2, 3, 4, 5][order], source: "photo" };
  const table = {
    burns: [1, 2, 2, 2, 3, 3],
    burns_then_tans: [2, 3, 3, 3, 4, 4],
    rarely_burns: [3, 4, 4, 4, 5, 6],
  };
  return { phototype: table[reaction][order], source: "photo_and_answer" };
}

const ROMAN = ["", "I", "II", "III", "IV", "V", "VI"];

function phototypeText(p) {
  if (!p?.phototype) return "";
  const parts = [t("Фототип {type}", { type: ROMAN[p.phototype] })];
  if (p.skin_tone) parts.push(t("тон {tone}", { tone: t(TONE_LABELS[p.skin_tone]) }));
  return parts.join(", ");
}

const PHOTOTYPE_EFFECT = {
  1: msg("Кожа быстро обгорает. В план берём SPF 50 и напоминаем обновлять его на солнце."),
  2: msg("Кожа быстро обгорает. В план берём SPF 50 и напоминаем обновлять его на солнце."),
  3: msg("SPF нужен каждый день, особенно летом и в горах."),
  4: msg("SPF нужен каждый день, особенно летом и в горах."),
  5: msg("После высыпаний и раздражения легко остаются пятна, поэтому SPF нужен каждый день, даже зимой."),
  6: msg("После высыпаний и раздражения легко остаются пятна, поэтому SPF нужен каждый день, даже зимой."),
};

/* ---------- The dialog ---------- */

let selfieResult = null; // { tone, ita }, then the answer
let selfieDone = null; // called with the result to save it

async function readPhoto(file) {
  const bitmap = await createImageBitmap(file, { imageOrientation: "from-image" });
  const scale = Math.min(1, 320 / Math.max(bitmap.width, bitmap.height));
  const canvas = document.getElementById("selfie-canvas");
  canvas.width = Math.round(bitmap.width * scale);
  canvas.height = Math.round(bitmap.height * scale);
  const ctx = canvas.getContext("2d", { willReadFrequently: true });
  ctx.drawImage(bitmap, 0, 0, canvas.width, canvas.height);
  bitmap.close?.();
  const found = skinToneFromPixels(ctx.getImageData(0, 0, canvas.width, canvas.height).data, canvas.width, canvas.height);
  // Only the reduced copy stays on screen until the dialog closes; the file itself is not kept.
  return found;
}

function showSelfieStep(step) {
  for (const id of ["selfie-intro", "selfie-result"]) {
    document.getElementById(id).classList.toggle("hidden", id !== step);
  }
}

function renderSelfieResult() {
  const { tone, reaction } = selfieResult;
  document.getElementById("selfie-swatch").style.background = TONE_SWATCH[tone];
  document.getElementById("selfie-tone").textContent = t("Тон кожи: {tone}", { tone: t(TONE_LABELS[tone]) });
  const host = document.getElementById("selfie-sun");
  host.innerHTML = SUN_REACTIONS.map(([id, label]) =>
    `<button type="button" class="sun-option" data-sun="${id}" aria-pressed="${reaction === id}">${t(label)}</button>`).join("");
  host.querySelectorAll("[data-sun]").forEach((btn) => btn.addEventListener("click", () => {
    selfieResult.reaction = btn.dataset.sun;
    renderSelfieResult();
    document.getElementById("selfie-save-btn").focus();
  }));
  const result = phototypeFrom(tone, reaction);
  document.getElementById("selfie-type").textContent = t("Фототип {type}", { type: ROMAN[result.phototype] })
    + (result.source === "photo" ? ` · ${t("по фото, без ответа")}` : "");
  document.getElementById("selfie-effect").textContent = t(PHOTOTYPE_EFFECT[result.phototype]);
}

function openSelfie(onDone) {
  selfieResult = null;
  selfieDone = onDone;
  document.getElementById("selfie-error").textContent = "";
  showSelfieStep("selfie-intro");
  openModal("selfie-modal");
}

const SELFIE_ERRORS = {
  no_skin: msg("Не нашли кожу в центре фото. Снимите лицо крупно, по центру, без маски и фильтров."),
  too_dark: msg("Фото слишком тёмное. Встаньте лицом к окну при дневном свете."),
  too_bright: msg("Фото пересвечено. Отойдите от яркого света или выключите вспышку."),
  failed: msg("Не удалось открыть фото. Попробуйте другое."),
};

function bindSelfie() {
  for (const id of ["selfie-camera", "selfie-file"]) {
    document.getElementById(id).addEventListener("change", async (event) => {
      const file = event.target.files[0];
      event.target.value = "";
      if (!file) return;
      let found;
      try {
        found = await readPhoto(file);
      } catch {
        found = { error: "failed" };
      }
      if (found.error) {
        document.getElementById("selfie-error").textContent = t(SELFIE_ERRORS[found.error]);
        return;
      }
      selfieResult = { ...found, reaction: null };
      renderSelfieResult();
      showSelfieStep("selfie-result");
      document.querySelector("#selfie-sun [data-sun]").focus();
    });
  }
  document.getElementById("selfie-retake-btn").addEventListener("click", () => {
    document.getElementById("selfie-error").textContent = "";
    showSelfieStep("selfie-intro");
  });
  document.getElementById("selfie-save-btn").addEventListener("click", async () => {
    const { tone, reaction } = selfieResult;
    const result = phototypeFrom(tone, reaction);
    closeModal("selfie-modal");
    const canvas = document.getElementById("selfie-canvas");
    canvas.width = canvas.height = 1; // drop the picture
    await selfieDone?.({ skin_tone: tone, sun_reaction: reaction, phototype: result.phototype, phototype_source: result.source });
  });
}
