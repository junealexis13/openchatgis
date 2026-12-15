import { initAuth } from "./auth.js?v=6";
import { getProviders, getSession } from "./api.js?v=8";
import { initChat } from "./chat.js?v=16";
import { initMap } from "./map.js?v=23";
import { initSettings } from "./settings.js?v=15";

initAuth();
initWelcome();
initAbout();
initFunctions();

try {
  const [providers, session] = await Promise.all([getProviders(), getSession()]);
  const settings = initSettings(providers, { guest: session.is_guest === true });
  const map = initMap(document.getElementById("map"), document.getElementById("legend"));
  initChat({ settings, map });
} catch (err) {
  const transcript = document.getElementById("transcript");
  if (transcript) transcript.textContent = err.message || "Could not start.";
}

function initWelcome() {
  const welcome = document.getElementById("welcome");
  const close = document.getElementById("welcome-close");
  if (!welcome || !close) return;
  const dismiss = () => {
    if (close.classList.contains("hidden")) return;
    welcome.classList.add("hidden");
  };
  close.addEventListener("click", dismiss);
  welcome.addEventListener("click", (event) => {
    if (!event.target.closest("[data-welcome-card]")) dismiss();
  });
  window.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && !welcome.classList.contains("hidden")) dismiss();
  });
  if (!close.classList.contains("hidden")) close.focus();
}

function initAbout() {
  bindDialog("about", ["about-btn", "about-btn-footer"], "about-close");
}

function initFunctions() {
  bindDialog("functions", ["functions-btn", "functions-btn-footer"], "functions-close");
}

function bindDialog(id, openerIds, closeId) {
  const dialog = document.getElementById(id);
  const openers = openerIds.map((openerId) => document.getElementById(openerId)).filter(Boolean);
  const close = document.getElementById(closeId);
  if (!dialog || !openers.length || !close) return;
  const show = () => {
    for (const otherId of ["about", "functions"]) {
      if (otherId === id) continue;
      const other = document.getElementById(otherId);
      if (!other || other.classList.contains("hidden")) continue;
      other.classList.add("hidden");
      other.setAttribute("aria-hidden", "true");
    }
    dialog.classList.remove("hidden");
    dialog.setAttribute("aria-hidden", "false");
    close.focus();
  };
  const hide = () => {
    dialog.classList.add("hidden");
    dialog.setAttribute("aria-hidden", "true");
    openers[0].focus();
  };
  for (const open of openers) open.addEventListener("click", show);
  close.addEventListener("click", hide);
  dialog.addEventListener("click", (event) => {
    if (event.target === dialog) hide();
  });
  window.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && !dialog.classList.contains("hidden")) hide();
  });
}
