import { initAuth } from "./auth.js?v=6";
import { getProviders, getSession } from "./api.js?v=8";
import { initChat } from "./chat.js?v=15";
import { initMap } from "./map.js?v=22";
import { initSettings } from "./settings.js?v=15";

initAuth();
initWelcome();
initAbout();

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
  const about = document.getElementById("about");
  const openers = [
    document.getElementById("about-btn"),
    document.getElementById("about-btn-footer"),
  ].filter(Boolean);
  const close = document.getElementById("about-close");
  if (!about || !openers.length || !close) return;
  const show = () => {
    about.classList.remove("hidden");
    about.setAttribute("aria-hidden", "false");
    close.focus();
  };
  const hide = () => {
    about.classList.add("hidden");
    about.setAttribute("aria-hidden", "true");
    openers[0].focus();
  };
  for (const open of openers) open.addEventListener("click", show);
  close.addEventListener("click", hide);
  about.addEventListener("click", (event) => {
    if (event.target === about) hide();
  });
  window.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && !about.classList.contains("hidden")) hide();
  });
}
