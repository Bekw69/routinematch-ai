/* Languages. Russian is the source: a phrase in the code is its own key in /static/i18n/en.json and kk.json.

   t("Осталось {left} из {total}", { left, total })   a phrase of the interface
   t("{n} {n|товар|товара|товаров}", { n })           forms for one, few and many
   tr(text)                                           a ready Russian text from the server or from a saved plan
   msg("...")                                         marks a phrase of a constant table, it is translated where it is shown

   Names of products, brands and people and everything the user typed never go through tr(). */

const msg = (text) => text;
const dictionaries = { ru: {} };
let dictionary = {};
const missingPhrases = new Set(); // read by the tests

const LOCALES = { ru: "ru-RU", en: "en-GB", kk: "kk-KZ" };
const locale = () => LOCALES[prefs.lang];

// Chrome has no Kazakh month and day names and prints "M12", so they are kept here.
const KK_MONTHS = ["қаңтар", "ақпан", "наурыз", "сәуір", "мамыр", "маусым", "шілде", "тамыз", "қыркүйек", "қазан", "қараша", "желтоқсан"];
const KK_MONTHS_SHORT = ["қаң", "ақп", "нау", "сәу", "мам", "мау", "шіл", "там", "қыр", "қаз", "қар", "жел"];
const KK_DAYS = ["жексенбі", "дүйсенбі", "сейсенбі", "сәрсенбі", "бейсенбі", "жұма", "сенбі"];
const KK_DAYS_SHORT = ["жс", "дс", "сс", "ср", "бс", "жм", "сб"];

/* A date in the chosen language. Options are those of toLocaleDateString: weekday, day, month. */
function formatDate(date, options) {
  if (prefs.lang !== "kk") return date.toLocaleDateString(locale(), options);
  const month = options.month && (options.month === "short" ? KK_MONTHS_SHORT : KK_MONTHS)[date.getMonth()];
  const weekday = options.weekday && (options.weekday === "short" ? KK_DAYS_SHORT : KK_DAYS)[date.getDay()];
  return [weekday, [options.day && date.getDate(), month].filter(Boolean).join(" ")].filter(Boolean).join(", ");
}

function pluralIndex(n, forms) {
  const last = n % 10, tens = n % 100;
  if (forms === 2) return n === 1 ? 0 : 1;
  if (last === 1 && tens !== 11) return 0;
  return last >= 2 && last <= 4 && (tens < 12 || tens > 14) ? 1 : 2;
}

function fill(template, params) {
  return template.replace(/\{(\w+)(?:\|([^}]+))?\}( (?=\S))?/g, (whole, name, forms, space = "") => {
    if (!(name in params)) return whole;
    const value = params[name];
    if (forms) {
      const list = forms.split("|");
      return list[pluralIndex(Math.abs(value), list.length)] + space;
    }
    // A number stays on one line with its noun.
    return value + (space && typeof value === "number" ? "\u00a0" : space);
  });
}

function t(phrase, params = {}) {
  const found = prefs.lang === "ru" ? phrase : dictionary[phrase];
  if (found === undefined) missingPhrases.add(phrase);
  return fill(found ?? phrase, params);
}

/* ---------- Texts made by the server ----------
   Saved plans and the chat history are stored in Russian, so they can be shown in any language later.
   A text is matched against phrases with gaps, marked with "~" in the dictionaries. A long answer is read phrase by phrase. */
const MONEY = String.raw`[+−-]?\$?\d{1,3}(?:[ \u00a0]?\d{3})*(?:[.,]\d+)?(?:[ \u00a0]?₸)?`;
const GAPS = { n: String.raw`\d+(?:[.,]\d+)?`, money: MONEY, delta: String.raw`(?:${MONEY}|без изменения цены|0)`, pct: String.raw`\d+%` };
let patterns = [];
const readTexts = new Map();

function buildPatterns() {
  readTexts.clear();
  patterns = Object.keys(dictionary).filter((key) => key.startsWith("~")).map((key) => {
    const source = key.replace(/^~/, "");
    const names = [];
    const body = source.split(/(\{\w+(?:\|[^}]+)?\})/).map((part) => {
      const gap = part.match(/^\{(\w+)(?:\|([^}]+))?\}$/);
      if (!gap) return part.replace(/[.*+?^${}()|[\]\\]/g, "\\$&").replace(/ /g, "[ \\u00a0]");
      if (gap[2]) return `(?:${gap[2].split("|").join("|")})`;
      names.push(gap[1]);
      return `(${GAPS[gap[1].replace(/\d+$/, "")] || "[^\\n]+?"})`;
    }).join("");
    return { head: source.split("{")[0].slice(0, 12).replace(/ /g, "\u00a0"), regex: new RegExp(`^${body}$`), names, target: dictionary[key], size: source.length };
  }).sort((a, b) => b.size - a.size); // the most specific phrase wins
}

function readWhole(text) {
  const exact = dictionary[text] ?? dictionary[text.replace(/\u00a0/g, " ")];
  if (exact !== undefined) return exact;
  const start = text.slice(0, 12).replace(/ /g, "\u00a0");
  for (const p of patterns) {
    if (!start.startsWith(p.head.slice(0, start.length)) || !p.names.length) continue;
    const found = text.match(p.regex);
    if (!found) continue;
    const params = {};
    let ok = true;
    p.names.forEach((name, i) => {
      const raw = found[i + 1];
      const kind = name.replace(/\d+$/, "");
      if (kind === "name" || kind === "money" || kind === "pct") params[name] = raw;
      else if (kind === "mix") params[name] = readLabels(raw);
      else if (kind === "variant") params[name] = raw.split(" · ").map((part) => readWhole(part) ?? part).join(" · ");
      else if (kind === "n") params[name] = Number(raw.replace(",", "."));
      else {
        const value = readText(raw);
        if (value === null) ok = false;
        params[name] = value;
      }
    });
    if (ok) return fill(p.target, params);
  }
  return null;
}

// "Шампунь (Elseve…), Крем для рук — Dove": labels are ours, names stay.
function readLabels(text) {
  return text.replace(/(^|, |«)([А-ЯЁ][^:«»]*?(?: \(SPF\))?)(?=: | \(| — )/g, (whole, before, label) => before + (readWhole(label) ?? label));
}

/* The whole text, or its longest known beginning followed by the rest. Null when nothing fits. */
function readText(text) {
  if (!/[А-Яа-яЁё]/.test(text)) return text;
  if (readTexts.has(text)) return readTexts.get(text);
  readTexts.set(text, null); // a guard against endless recursion
  let result = readWhole(text);
  if (result === null) {
    const cuts = [...text.matchAll(/[.!?:;,»)]?(\n+|[ \u00a0](?:·|—)[ \u00a0]|[ \u00a0])/g)].map((m) => [m.index + m[0].length - m[1].length, m[1]]);
    for (const [at, gap] of cuts.reverse()) {
      const head = text.slice(0, at), punctuation = head.match(/[;,]$/)?.[0] || "";
      if (gap === " " && !/[.!?:;,»)]$/.test(head)) continue;
      const first = readWhole(head) ?? (punctuation ? readWhole(head.slice(0, -1)) : null);
      if (first === null) continue;
      const rest = readText(text.slice(at + gap.length));
      if (rest === null) continue;
      result = first + (punctuation && !first.endsWith(punctuation) ? punctuation : "") + gap + rest;
      break;
    }
  }
  readTexts.set(text, result);
  return result;
}

function tr(text) {
  if (!text || prefs.lang === "ru" || typeof text !== "string") return text ?? "";
  const lead = text.match(/^\s*/)[0], tail = text.match(/\s*$/)[0];
  const body = text.slice(lead.length, text.length - tail.length);
  let found = readText(body);
  if (found === null) {
    // "Увлажнение" and "увлажнение" are one phrase.
    const swapped = body[0] === body[0].toLowerCase() ? body[0].toUpperCase() + body.slice(1) : body[0].toLowerCase() + body.slice(1);
    const other = readText(swapped);
    if (other !== null) found = body[0] === body[0].toLowerCase() ? other[0].toLowerCase() + other.slice(1) : other[0].toUpperCase() + other.slice(1);
  }
  if (found === null) missingPhrases.add(`tr: ${body}`);
  return lead + (found ?? body) + tail;
}

/* Lists of labels from /api/metadata: only labels and hints are text, ids stay as they are. */
function localizeMetadata(node) {
  if (Array.isArray(node)) return node.map(localizeMetadata);
  if (!node || typeof node !== "object") return node;
  return Object.fromEntries(Object.entries(node).map(([key, value]) => {
    if (typeof value === "string") return [key, ["label", "hint", "scope", "disclosure"].includes(key) ? tr(value) : value];
    if (key === "domain_labels") return [key, Object.fromEntries(Object.entries(value).map(([id, label]) => [id, tr(label)]))];
    return [key, localizeMetadata(value)];
  }));
}

/* ---------- The page itself ---------- */
const STATIC_ATTRIBUTES = ["placeholder", "aria-label", "title", "alt", "data-prompt"];
let staticPhrases = [];

// Called once, before anything is drawn: later nodes are made by t() already.
function collectStaticPhrases() {
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  while (walker.nextNode()) {
    const node = walker.currentNode;
    if (/[А-Яа-яЁё]/.test(node.data) && !node.parentElement.closest("script, [translate=no]")) staticPhrases.push([node, "data", node.data]);
  }
  document.body.querySelectorAll(STATIC_ATTRIBUTES.map((a) => `[${a}]`).join()).forEach((el) => {
    if (el.closest("[translate=no]")) return;
    STATIC_ATTRIBUTES.forEach((name) => {
      const value = el.getAttribute(name);
      if (value && /[А-Яа-яЁё]/.test(value)) staticPhrases.push([el, name, value]);
    });
  });
}

function drawStaticPhrases() {
  staticPhrases = staticPhrases.filter(([node]) => node.isConnected);
  for (const [node, name, source] of staticPhrases) {
    const phrase = source.trim().replace(/\s+/g, " ");
    const text = source.match(/^\s*/)[0] + t(phrase) + source.match(/\s*$/)[0];
    if (name === "data") node.data = text;
    else node.setAttribute(name, text);
  }
}

async function loadLanguage(lang) {
  if (!dictionaries[lang]) {
    const response = await fetch(`/static/i18n/${lang}.json`);
    if (!response.ok) throw new Error(`i18n ${response.status}`);
    dictionaries[lang] = await response.json();
  }
  prefs.lang = lang;
  dictionary = dictionaries[lang];
  if (lang !== "ru") buildPatterns();
  document.documentElement.lang = lang;
}

async function startLanguage() {
  collectStaticPhrases();
  try {
    await loadLanguage(prefs.lang);
  } catch {
    await loadLanguage("ru"); // better Russian than an empty page
  }
  drawStaticPhrases();
  delete document.documentElement.dataset.translating;
}
