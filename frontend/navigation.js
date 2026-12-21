/* Sections have addresses (#shelf): a section opens from its top, Back and Forward return to the old position.
   The profile editor is protected here too, because leaving it is always a navigation. */

const VIEWS = ["today", "routine", "shelf", "chat", "profile"];
const SCROLL_STORAGE_KEY = "myselfcare_scroll"; // this tab only, positions and nothing else
const nav = { index: 0, spots: [], bounced: null };

const sectionTitle = (viewName) => `${document.getElementById(`view-${viewName}`).getAttribute("aria-label")}. MySelfCare`;

function showView(viewName, moveFocus = true) {
  state.activeView = viewName;
  document.querySelectorAll(".nav-tab").forEach((btn) => {
    const active = btn.dataset.view === viewName;
    btn.classList.toggle("active", active);
    if (active) btn.setAttribute("aria-current", "page");
    else btn.removeAttribute("aria-current");
  });
  document.querySelectorAll(".view").forEach((sec) => {
    sec.classList.toggle("hidden", sec.id !== `view-${viewName}`);
    sec.classList.toggle("active", sec.id === `view-${viewName}`);
  });
  const section = document.getElementById(`view-${viewName}`);
  document.title = sectionTitle(viewName);
  if (moveFocus) keepFocusVisible();
  if (viewName === "chat") scrollChatToBottom();
}

// The focused button may have disappeared with its section. Then the keyboard continues from the open section.
function keepFocusVisible() {
  const focused = document.activeElement;
  if (focused && focused !== document.body && focused.getClientRects().length) return;
  const section = document.getElementById(`view-${state.activeView}`);
  section.tabIndex = -1;
  section.focus({ preventScroll: true });
}

function switchView(viewName) {
  if (viewName !== state.activeView) {
    nav.spots[nav.index] = window.scrollY;
    nav.index += 1;
    nav.spots.length = nav.index;
    history.pushState({ view: viewName, index: nav.index }, "", `#${viewName}`);
  }
  showView(viewName);
  window.scrollTo(0, 0);
}

function onHistoryMove(event) {
  if (nav.bounced) { // our own step back to the profile while the user decides
    const ask = nav.bounced;
    nav.bounced = null;
    return ask();
  }
  const view = VIEWS.find((v) => v === (event.state?.view || window.location.hash.slice(1))) || homeView();
  const index = event.state?.index ?? nav.index + 1;
  const steps = index - nav.index;
  if (state.activeView === "profile" && view !== "profile" && profileDirty()) {
    nav.bounced = () => guardProfile(() => history.go(steps));
    history.go(-steps);
    return;
  }
  [...dialogs.keys()].forEach((modal) => closeModal(modal.id));
  if (state.activeView === "profile" && view !== "profile") toggleProfileEditor(false);
  if (!event.state) history.replaceState({ view, index }, "");
  const spot = nav.spots[index] || 0;
  nav.index = index;
  showView(view);
  window.scrollTo(0, spot);
}

/* After a reload the content arrives later than the page, so the position is restored when it is drawn. */
function startNavigation(contentReady) {
  history.scrollRestoration = "manual";
  try { nav.spots = JSON.parse(sessionStorage.getItem(SCROLL_STORAGE_KEY)) || []; } catch { nav.spots = []; }
  const view = VIEWS.find((v) => v === window.location.hash.slice(1)) || homeView();
  nav.index = history.state?.index ?? 0;
  history.replaceState({ view, index: nav.index }, "");
  showView(view, false);
  const { index } = nav;
  const spot = nav.spots[index] || 0;
  contentReady.finally(() => requestAnimationFrame(() => {
    if (nav.index === index && !window.scrollY) window.scrollTo(0, spot);
    window.addEventListener("scroll", () => { nav.spots[nav.index] = window.scrollY; }, { passive: true });
  }));
  window.addEventListener("popstate", onHistoryMove);
  window.addEventListener("pagehide", () => {
    try { sessionStorage.setItem(SCROLL_STORAGE_KEY, JSON.stringify(nav.spots)); } catch { /* private mode */ }
  });
  window.addEventListener("beforeunload", (event) => { if (profileDirty()) event.preventDefault(); });
}

/* ---------- Unsaved profile ---------- */
const profileFields = () => [["profile-name-input", state.displayName], ["profile-bio-input", state.bio]];

function profileDirty() {
  return !document.getElementById("profile-editor").classList.contains("hidden")
    && (state.avatarDraft !== undefined
      || profileFields().some(([id, saved]) => document.getElementById(id).value.trim() !== (saved || "").trim()));
}

function toggleProfileEditor(open) {
  const editor = document.getElementById("profile-editor");
  const button = document.getElementById("profile-edit-btn");
  const hadFocus = editor.contains(document.activeElement);
  editor.classList.toggle("hidden", !open);
  document.getElementById("profile-who").classList.toggle("hidden", open);
  button.setAttribute("aria-expanded", String(open));
  if (!open) state.avatarDraft = undefined; // a photo that was not saved is dropped with the rest
  renderIdentityUI();
  if (open) {
    profileFields().forEach(([id, saved]) => { document.getElementById(id).value = saved || ""; });
    renderEditorNotes();
    document.getElementById("profile-name-input").focus();
  } else if (hadFocus) {
    button.focus();
  }
}

function renderEditorNotes() {
  const left = 160 - document.getElementById("profile-bio-input").value.length;
  document.getElementById("profile-bio-left").textContent = t("Осталось символов: {left}", { left });
  document.getElementById("profile-dirty-note").textContent = profileDirty() ? t("Изменения не сохранены") : "";
}

let afterProfile = null;
/* Run an action that leaves the editor. With unsaved changes ask first. */
function guardProfile(action) {
  if (!profileDirty()) {
    toggleProfileEditor(false);
    return action();
  }
  afterProfile = action;
  openModal("leave-modal");
}

function bindNavigation() {
  document.querySelectorAll(".nav-tab").forEach((btn) => btn.addEventListener("click", () => {
    if (btn.dataset.view === state.activeView) window.scrollTo(0, 0);
    else guardProfile(() => { switchView(btn.dataset.view); btn.focus({ preventScroll: true }); });
  }));
  document.getElementById("brand-home").addEventListener("click", () => guardProfile(() => {
    state.wizardOpen = false;
    switchView(homeView());
    renderAll();
  }));
  document.getElementById("skip-link").addEventListener("click", (event) => {
    event.preventDefault(); // the address belongs to the sections
    const section = document.getElementById(`view-${state.activeView}`);
    section.tabIndex = -1;
    section.focus();
  });

  document.getElementById("profile-edit-btn").addEventListener("click", () => toggleProfileEditor(true));
  document.getElementById("profile-avatar-btn").addEventListener("click", () => {
    if (document.getElementById("profile-editor").classList.contains("hidden")) toggleProfileEditor(true);
    const input = document.getElementById("avatar-file-input");
    input.value = "";
    input.click();
  });
  document.getElementById("profile-cancel-btn").addEventListener("click", () => toggleProfileEditor(false));
  document.getElementById("profile-editor").addEventListener("input", renderEditorNotes);
  document.getElementById("profile-editor").addEventListener("keydown", (event) => {
    if (event.key !== "Escape" || event.isComposing) return;
    event.stopPropagation(); // the same key press must not close the question it opens
    guardProfile(() => {});
  });
  document.getElementById("leave-save-btn").addEventListener("click", async () => {
    const action = afterProfile;
    closeModal("leave-modal");
    if (await saveProfileIdentity()) action();
  });
  document.getElementById("leave-drop-btn").addEventListener("click", () => {
    const action = afterProfile;
    closeModal("leave-modal");
    toggleProfileEditor(false);
    action();
  });

  // Two tabs of the login window: arrows move between them, as screen reader users expect.
  document.querySelector(".auth-tabs").addEventListener("keydown", (event) => {
    if (!["ArrowLeft", "ArrowRight"].includes(event.key)) return;
    setAuthTab(state.authTab === "login" ? "register" : "login");
    document.querySelector(".auth-tab.active").focus();
  });
}
