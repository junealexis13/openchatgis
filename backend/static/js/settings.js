import { getLookup, saveLookup } from "./api.js?v=8";

const SETTINGS_KEY = "openchatgis.settings";
const GEE_TOKEN_KEY = "openchatgis.geeRefreshToken";
const GEE_SA_KEY = "openchatgis.geeServiceAccount";

export function initSettings(allProviders, { guest = false } = {}) {
  const providers = guest ? allProviders.filter((item) => item.id === "openai") : allProviders;
  for (const id of ["provider-field", "api-key-section"]) {
    document.getElementById(id)?.classList.toggle("hidden", guest);
  }
  document.getElementById("guest-note")?.classList.toggle("hidden", !guest);
  const providerEl = document.getElementById("provider");
  const modelEl = document.getElementById("model");
  const modelSelect = document.getElementById("model-select");
  const sessionModel = document.getElementById("session-model");
  const sessionModelField = document.getElementById("session-model-field");
  const baseUrlEl = document.getElementById("base-url");
  const baseUrlField = document.getElementById("base-url-field");
  const keyInput = document.getElementById("api-key");
  const geeProject = document.getElementById("gee-project");
  const geeStatus = document.getElementById("gee-status");
  const geeMessage = document.getElementById("gee-message");
  const geeSaStatus = document.getElementById("gee-sa-status");
  const geeSaMessage = document.getElementById("gee-sa-message");
  const geeSaJson = document.getElementById("gee-sa-json");
  const geeSaFile = document.getElementById("gee-sa-file");
  const googlePanel = document.getElementById("gee-google-panel");
  const servicePanel = document.getElementById("gee-service-panel");
  const setupStatus = document.getElementById("setup-status");
  const menuBtn = document.getElementById("menu-btn");
  const drawer = document.getElementById("settings-drawer");
  const backdrop = document.getElementById("settings-backdrop");

  const saved = loadSettings();
  for (const provider of providers) {
    const option = document.createElement("option");
    option.value = provider.id;
    option.textContent = provider.label;
    providerEl.appendChild(option);
  }
  providerEl.value = providers.some((item) => item.id === saved.provider) ? saved.provider : (providers[0]?.id || "");
  baseUrlEl.value = saved.baseUrl || "";
  keyInput.value = cleanKey(saved.apiKey || "");
  geeProject.value = saved.geeProject || "";
  const authInputs = document.querySelectorAll('input[name="gee-auth"]');
  for (const input of authInputs) {
    input.checked = input.value === (saved.geeAuth === "service_account" ? "service_account" : "google");
  }
  let shownProvider = providerEl.value;
  const listeners = [];
  syncProvider(providers);
  syncModelControl(saved.model || defaultModel(providers, providerEl.value));
  syncAuthPanels();
  paintStatus();
  if (takeJustSaved()) showSavedToast("Earth Engine login saved in this browser.");

  providerEl.addEventListener("change", () => {
    const current = modelValue();
    const previousDefault = defaultModel(providers, shownProvider);
    const previousModels = modelsFor(shownProvider);
    const nextModels = modelsFor(providerEl.value);
    let next = current;
    if (nextModels.length) {
      next = nextModels.includes(current) ? current : defaultModel(providers, providerEl.value);
    } else if (!current || current === previousDefault || previousModels.includes(current)) {
      next = defaultModel(providers, providerEl.value);
    }
    shownProvider = providerEl.value;
    syncProvider(providers);
    syncModelControl(next);
    persist();
    emit();
  });
  modelEl.addEventListener("change", () => {
    persist();
    emit();
  });
  modelSelect.addEventListener("change", () => {
    if (sessionModel) sessionModel.value = modelSelect.value;
    persist();
    emit();
  });
  if (sessionModel) {
    sessionModel.addEventListener("change", () => {
      modelSelect.value = sessionModel.value;
      persist();
      emit();
    });
  }
  baseUrlEl.addEventListener("change", persist);
  geeProject.addEventListener("change", () => {
    persist();
    paintStatus();
  });
  for (const input of authInputs) {
    input.addEventListener("change", () => {
      syncAuthPanels();
      persist();
      paintStatus();
    });
  }

  menuBtn.addEventListener("click", () => {
    if (drawer.classList.contains("translate-x-0")) closeDrawer();
    else openDrawer();
  });
  document.getElementById("settings-close").addEventListener("click", closeDrawer);
  backdrop.addEventListener("click", closeDrawer);
  window.addEventListener("keydown", (event) => {
    if (event.key === "Escape") closeDrawer();
  });

  document.getElementById("key-save").addEventListener("click", () => {
    persist();
    paintStatus();
    if (keyInput.value) showSavedToast("API key saved in this browser.");
  });
  document.getElementById("key-clear").addEventListener("click", () => {
    keyInput.value = "";
    persist();
    paintStatus();
  });

  document.getElementById("gee-connect").addEventListener("click", () => {
    persist();
    showGeeMessage("");
    const nonce = newNonce();
    try {
      sessionStorage.setItem("openchatgis.geeNonce", nonce);
    } catch (_err) {
      /* sessionStorage can be blocked; the callback then cannot confirm this tab */
    }
    const popupUrl = `/auth/gee/start?popup=1&nonce=${encodeURIComponent(nonce)}`;
    const popup = window.open(popupUrl, "openchatgis-gee", "popup,width=520,height=720");
    if (!popup) {
      window.location.href = `/auth/gee/start?nonce=${encodeURIComponent(nonce)}`;
      return;
    }
    popup.focus();
  });
  document.getElementById("gee-disconnect").addEventListener("click", () => {
    localStorage.removeItem(GEE_TOKEN_KEY);
    paintStatus();
  });

  document.getElementById("gee-sa-save").addEventListener("click", () => {
    saveServiceAccount(geeSaJson.value);
  });
  geeSaFile.addEventListener("change", () => {
    const file = geeSaFile.files && geeSaFile.files[0];
    if (!file) return;
    const reader = new FileReader();
    reader.onload = () => saveServiceAccount(String(reader.result || ""));
    reader.onerror = () => showSaMessage("Could not read that file.");
    reader.readAsText(file);
  });
  document.getElementById("gee-sa-clear").addEventListener("click", () => {
    localStorage.removeItem(GEE_SA_KEY);
    geeSaJson.value = "";
    geeSaFile.value = "";
    showSaMessage("");
    paintStatus();
  });

  window.addEventListener("message", (event) => {
    if (event.origin !== window.location.origin) return;
    applyGeeResult(event.data || {});
  });
  try {
    const channel = new BroadcastChannel("openchatgis-gee");
    channel.addEventListener("message", (event) => applyGeeResult(event.data || {}));
  } catch (_err) {
    /* this browser has no BroadcastChannel */
  }
  window.addEventListener("storage", (event) => {
    if (event.key === GEE_TOKEN_KEY || event.key === GEE_SA_KEY) paintStatus();
  });
  window.addEventListener("focus", paintStatus);

  function applyGeeResult(data) {
    if (data.type !== "openchatgis-gee") return;
    if (!geeNonceMatches(data.nonce)) return;
    try {
      sessionStorage.removeItem("openchatgis.geeNonce");
    } catch (_err) {
      /* ignore */
    }
    if (data.refreshToken) {
      localStorage.setItem(GEE_TOKEN_KEY, data.refreshToken);
      showGeeMessage("");
      showSavedToast("Earth Engine login saved in this browser.");
    } else if (data.error) {
      showGeeMessage(data.error);
      openDrawer();
    }
    paintStatus();
  }

  function saveServiceAccount(text) {
    const raw = String(text || "").trim();
    if (!raw) {
      showSaMessage(localStorage.getItem(GEE_SA_KEY) ? "" : "Paste a service account JSON key.");
      return;
    }
    if (raw.length > 20000) {
      showSaMessage("That key file is too large.");
      return;
    }
    let info;
    try {
      info = parseServiceAccount(raw);
    } catch (err) {
      showSaMessage(err.message || "Use a Google service account JSON key.");
      return;
    }
    localStorage.setItem(GEE_SA_KEY, JSON.stringify(info));
    if (!geeProject.value.trim() && info.project_id) geeProject.value = String(info.project_id);
    geeSaJson.value = "";
    geeSaFile.value = "";
    showSaMessage("");
    persist();
    paintStatus();
    showSavedToast("Service account key saved in this browser.");
  }

  function persist() {
    const next = {
      provider: providerEl.value,
      model: modelValue(),
      baseUrl: baseUrlEl.value.trim(),
      apiKey: cleanKey(keyInput.value),
      geeProject: geeProject.value.trim(),
      geeAuth: authMode(),
    };
    keyInput.value = next.apiKey;
    localStorage.setItem(SETTINGS_KEY, JSON.stringify(next));
    saved.provider = next.provider;
    saved.model = next.model;
    saved.geeAuth = next.geeAuth;
  }

  function emit() {
    for (const listener of listeners) listener();
  }

  function modelsFor(id) {
    const found = providers.find((item) => item.id === id);
    return Array.isArray(found?.models) ? found.models : [];
  }

  function modelValue() {
    if (modelsFor(providerEl.value).length) return modelSelect.value;
    return modelEl.value.trim();
  }

  function syncModelControl(preferred) {
    const models = modelsFor(providerEl.value);
    const fallback = defaultModel(providers, providerEl.value);
    if (models.length) {
      fillSelect(modelSelect, models);
      if (sessionModel) fillSelect(sessionModel, models);
      const want = String(preferred ?? "").trim();
      const chosen = models.includes(want) ? want : fallback;
      modelSelect.value = chosen;
      if (sessionModel) sessionModel.value = chosen;
      modelSelect.classList.remove("hidden");
      modelEl.classList.add("hidden");
      if (sessionModelField) sessionModelField.classList.remove("hidden");
      return;
    }
    modelSelect.classList.add("hidden");
    modelEl.classList.remove("hidden");
    if (sessionModelField) sessionModelField.classList.add("hidden");
    if (preferred != null) modelEl.value = preferred;
  }

  function syncProvider(list) {
    const selected = list.find((item) => item.id === providerEl.value);
    baseUrlField.classList.toggle("hidden", !selected?.needs_base_url);
  }

  function syncAuthPanels() {
    const service = authMode() === "service_account";
    googlePanel.classList.toggle("hidden", service);
    servicePanel.classList.toggle("hidden", !service);
  }

  function authMode() {
    const picked = document.querySelector('input[name="gee-auth"]:checked');
    return picked && picked.value === "service_account" ? "service_account" : "google";
  }

  function openDrawer() {
    drawer.classList.remove("-translate-x-full");
    drawer.classList.add("translate-x-0");
    drawer.setAttribute("aria-hidden", "false");
    backdrop.classList.remove("hidden");
    menuBtn.setAttribute("aria-expanded", "true");
  }

  function closeDrawer() {
    drawer.classList.add("-translate-x-full");
    drawer.classList.remove("translate-x-0");
    drawer.setAttribute("aria-hidden", "true");
    backdrop.classList.add("hidden");
    menuBtn.setAttribute("aria-expanded", "false");
  }

  function showGeeMessage(text) {
    geeMessage.textContent = text || "";
    geeMessage.classList.toggle("hidden", !text);
  }

  function showSaMessage(text) {
    geeSaMessage.textContent = text || "";
    geeSaMessage.classList.toggle("hidden", !text);
  }

  function paintStatus() {
    const project = geeProject.value.trim();
    const tokenOn = Boolean(localStorage.getItem(GEE_TOKEN_KEY) && project);
    const account = readServiceAccount();
    const serviceOn = Boolean(account.info && (project || account.info.project_id));
    const mode = authMode();
    const on = mode === "service_account" ? serviceOn : tokenOn;
    if (mode === "service_account") {
      geeStatus.textContent = serviceOn ? "Connected with service account" : "Not connected";
      geeSaStatus.textContent = account.info
        ? `Key saved for ${account.info.client_email}`
        : (account.error || "No key saved");
    } else {
      geeStatus.textContent = tokenOn ? "Connected with Google" : "Not connected";
      geeSaStatus.textContent = "";
    }
    const keyLabel = guest ? "Guest" : (keyInput.value ? "Key set" : "No key");
    const eeLabel = on ? "EE on" : "EE off";
    setupStatus.textContent = `${keyLabel} · ${eeLabel}`;
  }

  function readServiceAccount() {
    const raw = localStorage.getItem(GEE_SA_KEY) || "";
    if (!raw) return { raw: "", info: null, error: "" };
    try {
      return { raw, info: parseServiceAccount(raw), error: "" };
    } catch (err) {
      return { raw: "", info: null, error: err.message || "Saved key could not be read." };
    }
  }

  const lookupCloud = document.getElementById("lookup-cloud");
  const lookupMask = document.getElementById("lookup-mask");
  const lookupBackscatter = document.getElementById("lookup-backscatter");
  const lookupSources = document.getElementById("lookup-sources");
  const lookupSave = document.getElementById("lookup-save");
  const lookupFields = document.getElementById("lookup-fields");
  const lookupNote = document.getElementById("lookup-note");
  const lookupMessage = document.getElementById("lookup-message");

  function initLookup() {
    if (!lookupCloud || !lookupBackscatter || !lookupSources || !lookupSave) return;
    lookupSave.addEventListener("click", saveLookupForm);
    loadLookupForm();
  }

  async function loadLookupForm() {
    try {
      const payload = await getLookup();
      paintLookup(payload.lookup, payload.catalog, payload.signed_in);
      showLookupMessage("");
    } catch (err) {
      showLookupMessage(err.message || "Could not load lookup defaults.");
      paintIndexGroups(null);
      if (lookupFields) lookupFields.disabled = true;
    }
  }

  function paintIndexGroups(catalog) {
    const host = document.getElementById("index-groups");
    if (!host) return;
    host.replaceChildren();
    const groups = catalog && catalog.indices;
    if (!Array.isArray(groups) || !groups.length) {
      const note = document.createElement("p");
      note.className = "text-muted";
      note.textContent = "Could not load the index guide.";
      host.append(note);
      return;
    }
    for (const group of groups) {
      const details = document.createElement("details");
      details.className = "index-group mb-2";
      const summary = document.createElement("summary");
      summary.className = "text-sm font-semibold text-brass py-1";
      summary.textContent = group.label || "";
      details.append(summary);
      const list = document.createElement("div");
      list.className = "mt-1 mb-2";
      for (const item of group.indices || []) {
        const row = document.createElement("article");
        row.className = "index-guide";
        const name = document.createElement("h3");
        name.className = "text-sm font-semibold";
        name.textContent = item.label || "";
        row.append(name);
        if (item.use) {
          const use = document.createElement("p");
          use.className = "text-xs leading-relaxed mt-1";
          use.textContent = item.use;
          row.append(use);
        }
        const formulaLabel = document.createElement("p");
        formulaLabel.className = "text-xs font-semibold mt-2";
        formulaLabel.textContent = "Formula";
        row.append(formulaLabel);
        const equation = document.createElement("p");
        equation.className = "text-xs leading-relaxed";
        equation.textContent = item.equation || "";
        row.append(equation);
        if (item.source) {
          const source = document.createElement("p");
          source.className = "index-source text-muted mt-1";
          appendCitation(source, item.source);
          row.append(source);
        }
        list.append(row);
      }
      details.append(list);
      host.append(details);
    }
  }

  function appendCitation(node, source) {
    const parts = String(source).split("*");
    parts.forEach((part, index) => {
      if (!part) return;
      if (index % 2 === 1) {
        const title = document.createElement("em");
        title.textContent = part;
        node.append(title);
      } else {
        node.append(document.createTextNode(part));
      }
    });
  }

  function paintLookup(lookup, catalog, signedIn) {
    paintIndexGroups(catalog);
    if (!lookup || !catalog) return;
    lookupCloud.value = String(lookup.cloud_cover ?? 20);
    lookupMask.checked = lookup.mask_clouds !== false;
    lookupBackscatter.value = String(lookup.backscatter_threshold ?? 1.15);
    lookupSources.replaceChildren();
    for (const level of catalog.levels || []) {
      const block = document.createElement("div");
      block.className = "mb-3";
      const heading = document.createElement("p");
      heading.className = "text-sm font-semibold mb-1";
      heading.textContent = level.label;
      block.append(heading);
      for (const product of catalog.products || []) {
        const label = document.createElement("label");
        label.className = "block mb-2";
        label.append(document.createTextNode(product.label));
        const select = document.createElement("select");
        select.className = "block w-full mt-1 px-2 py-1 bg-ink text-paper border border-line rounded";
        select.dataset.level = level.id;
        select.dataset.product = product.id;
        for (const sensor of catalog.sensors || []) {
          if (!(sensor.levels || []).includes(level.id)) continue;
          const option = document.createElement("option");
          option.value = sensor.id;
          option.textContent = `${sensor.label} · ${sensor.pixel_m} m`;
          select.append(option);
        }
        const chosen = lookup.sources?.[product.id]?.[level.id];
        if (chosen && [...select.options].some((option) => option.value === chosen)) {
          select.value = chosen;
        }
        label.append(select);
        block.append(label);
      }
      lookupSources.append(block);
    }
    const locked = !signedIn;
    if (lookupFields) lookupFields.disabled = locked;
    if (lookupNote) {
      lookupNote.textContent = locked
        ? "Sign in to keep these on the account."
        : "Saved on this account. Indices and composites can use different collections. Flood mapping uses this ratio.";
    }
  }

  async function saveLookupForm() {
    const raw = String(lookupCloud.value ?? "").trim();
    const cloud = Number(raw);
    if (!raw || !Number.isInteger(cloud) || cloud < 0 || cloud > 100) {
      showLookupMessage("Use a cloud cover limit from 0 to 100.");
      return;
    }
    const thresholdRaw = String(lookupBackscatter.value ?? "").trim();
    const threshold = Number(thresholdRaw);
    if (!thresholdRaw || !Number.isFinite(threshold) || threshold < 1 || threshold > 5) {
      showLookupMessage("Use a flood ratio from 1 to 5, for example 1.15.");
      return;
    }
    const sources = { index: {}, composite: {} };
    for (const select of lookupSources.querySelectorAll("select")) {
      const product = select.dataset.product;
      const level = select.dataset.level;
      if (!sources[product]) sources[product] = {};
      sources[product][level] = select.value;
    }
    lookupSave.disabled = true;
    try {
      const saved = await saveLookup({
        cloud_cover: cloud,
        mask_clouds: lookupMask.checked,
        backscatter_threshold: threshold,
        sources,
      });
      if (saved) {
        lookupCloud.value = String(saved.cloud_cover ?? cloud);
        lookupMask.checked = saved.mask_clouds !== false;
        lookupBackscatter.value = String(saved.backscatter_threshold ?? threshold);
      }
      showLookupMessage("");
      showSavedToast("Lookup defaults saved on this account.");
    } catch (err) {
      showLookupMessage(err.message || "Could not save lookup defaults.");
    } finally {
      lookupSave.disabled = false;
    }
  }

  function showLookupMessage(text) {
    if (!lookupMessage) return;
    lookupMessage.textContent = text || "";
    lookupMessage.classList.toggle("hidden", !text);
  }

  initLookup();

  return {
    read() {
      persist();
      const mode = authMode();
      const account = readServiceAccount();
      return {
        provider: providerEl.value,
        model: modelValue(),
        baseUrl: baseUrlEl.value.trim(),
        apiKey: guest ? "" : keyInput.value,
        guest,
        geeProject: geeProject.value.trim(),
        geeAuth: mode,
        geeRefreshToken: mode === "google" ? (localStorage.getItem(GEE_TOKEN_KEY) || "") : "",
        geeServiceAccount: mode === "service_account" ? account.raw : "",
      };
    },
    apply({ provider, model }) {
      if (provider && providers.some((item) => item.id === provider)) {
        providerEl.value = provider;
      }
      shownProvider = providerEl.value;
      syncProvider(providers);
      syncModelControl(model ?? "");
      persist();
    },
    defaultFor(id) {
      return defaultModel(providers, id);
    },
    onChange(listener) {
      listeners.push(listener);
    },
  };
}

function geeNonceMatches(nonce) {
  if (!nonce) return false;
  try {
    return sessionStorage.getItem("openchatgis.geeNonce") === nonce;
  } catch (_err) {
    return false;
  }
}

function takeJustSaved() {
  try {
    if (sessionStorage.getItem("openchatgis.geeJustSaved") !== "1") return false;
    sessionStorage.removeItem("openchatgis.geeJustSaved");
    return true;
  } catch (_err) {
    return false;
  }
}

function newNonce() {
  if (window.crypto && crypto.randomUUID) return crypto.randomUUID().replace(/-/g, "");
  const bytes = new Uint8Array(16);
  crypto.getRandomValues(bytes);
  return Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join("");
}

let savedToastTimer = 0;

function showSavedToast(text) {
  const toast = document.getElementById("save-toast");
  if (!toast) return;
  toast.textContent = text;
  toast.classList.remove("hidden");
  clearTimeout(savedToastTimer);
  savedToastTimer = setTimeout(() => toast.classList.add("hidden"), 2800);
}

function loadSettings() {
  try {
    return JSON.parse(localStorage.getItem(SETTINGS_KEY) || "{}");
  } catch (_err) {
    return {};
  }
}

function defaultModel(providers, id) {
  const found = providers.find((item) => item.id === id);
  return found?.default_model || "";
}

function fillSelect(select, models) {
  select.replaceChildren();
  for (const name of models) {
    const option = document.createElement("option");
    option.value = name;
    option.textContent = name;
    select.appendChild(option);
  }
}

function cleanKey(value) {
  return String(value || "").replace(/\s+/g, "");
}

function parseServiceAccount(text) {
  let info;
  try {
    info = JSON.parse(text);
  } catch (_err) {
    throw new Error("Service account key is not valid JSON.");
  }
  if (!info || info.type !== "service_account" || !info.private_key || !info.client_email) {
    throw new Error("Use a Google service account JSON key.");
  }
  return info;
}
