/* Theme and language of this browser. Loaded in <head>, so the page is drawn in the right colours at once. */

const LANGUAGES = [["kk", "Қаз", "Қазақша"], ["ru", "Рус", "Русский"], ["en", "Eng", "English"]];
const THEMES = ["system", "light", "dark"];
const prefs = { lang: "ru", theme: "system" };

const systemDark = window.matchMedia("(prefers-color-scheme: dark)");
const isDark = () => prefs.theme === "dark" || (prefs.theme === "system" && systemDark.matches);

function applyTheme() {
  const dark = isDark();
  document.documentElement.dataset.theme = dark ? "dark" : "light";
  document.querySelector("meta[name=theme-color]")?.setAttribute("content", dark ? "#141210" : "#ffffff");
}

function savePref(name, value) {
  prefs[name] = value;
  try { localStorage.setItem(`myselfcare_${name}`, value); } catch { /* private mode: works until the page is closed */ }
}

(() => {
  const read = (name, allowed) => {
    try {
      const value = localStorage.getItem(`myselfcare_${name}`);
      if (allowed.includes(value)) prefs[name] = value;
    } catch { /* private mode */ }
  };
  read("theme", THEMES);
  read("lang", LANGUAGES.map(([id]) => id));
  document.documentElement.lang = prefs.lang;
  // The page is written in Russian. Hide it for a moment until another language is ready.
  if (prefs.lang !== "ru") document.documentElement.dataset.translating = "";
  applyTheme();
  systemDark.addEventListener("change", () => { applyTheme(); document.dispatchEvent(new Event("themechange")); });
  // Another tab of the site changed the setting.
  window.addEventListener("storage", (event) => {
    if (event.key === "myselfcare_theme" && THEMES.includes(event.newValue)) {
      prefs.theme = event.newValue;
      applyTheme();
      document.dispatchEvent(new Event("themechange"));
    }
    if (event.key === "myselfcare_lang" && event.newValue !== prefs.lang) setLanguage(event.newValue);
  });
})();
