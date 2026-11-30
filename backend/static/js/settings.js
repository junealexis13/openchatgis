const SETTINGS_KEY = "openchatgis.settings";
const GEE_TOKEN_KEY = "openchatgis.geeRefreshToken";

export function initSettings(providers) {
  const providerEl = document.getElementById("provider");
  const modelEl = document.getElementById("model");
  const baseUrlEl = document.getElementById("base-url");
  const baseUrlField = document.getElementById("base-url-field");
  const keyInput = document.getElementById("api-key");
  const geeProject = document.getElementById("gee-project");
  const geeStatus = document.getElementById("gee-status");
  const geeMessage = document.getElementById("gee-message");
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
  modelEl.value = saved.model || defaultModel(providers, providerEl.value);
  baseUrlEl.value = saved.baseUrl || "";
  keyInput.value = cleanKey(saved.apiKey || "");
  geeProject.value = saved.geeProject || "";
  let shownProvider = providerEl.value;
  syncProvider(providers);
  paintStatus();

  providerEl.addEventListener("change", () => {
    const current = modelEl.value.trim();
    const previousDefault = defaultModel(providers, shownProvider);
    if (!current || current === previousDefault) {
      modelEl.value = defaultModel(providers, providerEl.value);
    }
    shownProvider = providerEl.value;
    syncProvider(providers);
    persist();
  });
  modelEl.addEventListener("change", persist);
  baseUrlEl.addEventListener("change", persist);
  geeProject.addEventListener("change", () => {
    persist();
    paintStatus();
  });

  menuBtn.addEventListener("click", () => {
    if (drawer.classList.contains("open")) closeDrawer();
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
  });
  document.getElementById("key-clear").addEventListener("click", () => {
    keyInput.value = "";
    persist();
    paintStatus();
  });

  document.getElementById("gee-connect").addEventListener("click", () => {
    persist();
    showGeeMessage("");
    const popup = window.open(
      "/auth/gee/start?popup=1",
      "openchatgis-gee",
      "popup,width=520,height=720",
    );
    if (!popup) {
      window.location.href = "/auth/gee/start";
      return;
    }
    popup.focus();
  });
  document.getElementById("gee-disconnect").addEventListener("click", () => {
    localStorage.removeItem(GEE_TOKEN_KEY);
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
    if (event.key === GEE_TOKEN_KEY) paintStatus();
  });
  window.addEventListener("focus", paintStatus);

  function applyGeeResult(data) {
    if (data.type !== "openchatgis-gee") return;
    if (data.refreshToken) {
      localStorage.setItem(GEE_TOKEN_KEY, data.refreshToken);
      showGeeMessage("");
    } else if (data.error) {
      showGeeMessage(data.error);
      openDrawer();
    }
    paintStatus();
  }

  function persist() {
    const next = {
      provider: providerEl.value,
      model: modelEl.value.trim(),
      baseUrl: baseUrlEl.value.trim(),
      apiKey: cleanKey(keyInput.value),
      geeProject: geeProject.value.trim(),
    };
    keyInput.value = next.apiKey;
    localStorage.setItem(SETTINGS_KEY, JSON.stringify(next));
    saved.provider = next.provider;
  }

  function syncProvider(list) {
    const selected = list.find((item) => item.id === providerEl.value);
    baseUrlField.classList.toggle("hidden", !selected?.needs_base_url);
  }

  function openDrawer() {
    drawer.classList.add("open");
    drawer.setAttribute("aria-hidden", "false");
    backdrop.classList.remove("hidden");
    menuBtn.setAttribute("aria-expanded", "true");
  }

  function closeDrawer() {
    drawer.classList.remove("open");
    drawer.setAttribute("aria-hidden", "true");
    backdrop.classList.add("hidden");
    menuBtn.setAttribute("aria-expanded", "false");
  }

  function showGeeMessage(text) {
    geeMessage.textContent = text || "";
    geeMessage.classList.toggle("hidden", !text);
  }

  function paintStatus() {
    const on = Boolean(localStorage.getItem(GEE_TOKEN_KEY) && geeProject.value.trim());
    geeStatus.textContent = on ? "Connected" : "Not connected";
    const keyLabel = keyInput.value ? "Key set" : "No key";
    setupStatus.textContent = `${keyLabel} · ${on ? "EE on" : "EE off"}`;
  }

  return {
    read() {
      persist();
      return {
        provider: providerEl.value,
        model: modelEl.value.trim(),
        baseUrl: baseUrlEl.value.trim(),
        apiKey: keyInput.value,
        geeProject: geeProject.value.trim(),
        geeRefreshToken: localStorage.getItem(GEE_TOKEN_KEY) || "",
      };
    },
  };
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

function cleanKey(value) {
  return String(value || "").replace(/\s+/g, "");
}
