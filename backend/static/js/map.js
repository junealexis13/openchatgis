const HOME = [12.3, 122];
const HOME_ZOOM = 5;

export function initMap(element, legendEl) {
  const map = L.map(element, { zoomControl: true }).setView(HOME, HOME_ZOOM);
  const basemap = map.createPane("basemap");
  basemap.style.zIndex = "100";
  L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
    attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>',
    referrerPolicy: "strict-origin-when-cross-origin",
    maxZoom: 19,
    pane: "basemap",
  }).addTo(map);

  const overlays = [];

  function clearOverlays() {
    while (overlays.length) map.removeLayer(overlays.pop());
    legendEl.classList.add("hidden");
    legendEl.innerHTML = "";
    hideMetadata();
  }

  function reset() {
    clearOverlays();
    map.setView(HOME, HOME_ZOOM);
  }

  function apply(layer) {
    if (!layer || !layer.type) return;
    if (layer.type === "geojson" && layer.geojson) {
      const group = L.geoJSON(layer.geojson, {
        style: layer.style || { color: "#eceae4", weight: 2, fill: false },
        onEachFeature(feature, leafletLayer) {
          const name = feature?.properties?.name;
          if (name) leafletLayer.bindPopup(String(name));
        },
      }).addTo(map);
      overlays.push(group);
      if (layer.fit && group.getBounds().isValid()) {
        map.fitBounds(group.getBounds(), { padding: [16, 16] });
      }
    }
    if (layer.type === "tile" && layer.url) {
      const tiles = L.tileLayer(layer.url, { opacity: 0.85, maxZoom: 19 });
      let drawn = false;
      tiles.on("tileload", () => {
        if (drawn || !layer.metadata) return;
        drawn = true;
        showMetadata(layer.metadata);
      });
      tiles.addTo(map);
      overlays.push(tiles);
      showLegend(legendEl, layer.legend);
    }
  }

  function invalidate() {
    map.invalidateSize();
  }

  setTimeout(invalidate, 0);
  window.addEventListener("resize", invalidate);
  bindMetadataDialog();
  return { apply, clearOverlays, reset, invalidate };
}

function showLegend(legendEl, legend) {
  if (!legend) {
    legendEl.classList.add("hidden");
    return;
  }
  const colors = (legend.colors || []).join(", ");
  legendEl.classList.remove("hidden");
  legendEl.innerHTML = "";
  const title = document.createElement("div");
  title.textContent = legend.label || "NDVI";
  const bar = document.createElement("div");
  bar.className = "h-2.5 my-1";
  bar.style.background = `linear-gradient(to right, ${colors})`;
  const ticks = document.createElement("div");
  ticks.className = "flex justify-between";
  const min = document.createElement("span");
  const max = document.createElement("span");
  min.textContent = legend.min;
  max.textContent = legend.max;
  ticks.append(min, max);
  legendEl.append(title, bar, ticks);
}

function showMetadata(metadata) {
  const card = document.getElementById("imagery-meta");
  if (!card || !metadata) return;
  card.classList.remove("hidden");
  card.replaceChildren();
  if (metadata.product) {
    const title = document.createElement("div");
    title.className = "font-semibold mb-1";
    title.textContent = metadata.product;
    card.append(title);
  }
  const rows = [
    ["Sensor", metadata.sensor],
    ["Date", metadata.date],
    ["Asset", metadata.asset],
  ];
  if (metadata.source) rows.unshift(["Source", metadata.source]);
  if (metadata.max_cloud != null && metadata.max_cloud !== "") {
    rows.push(["Cloud limit", `${metadata.max_cloud}%`]);
  }
  if (typeof metadata.cloud_mask === "boolean") {
    rows.push(["Cloud mask", metadata.cloud_mask ? "On" : "Off"]);
  }
  if (Number(metadata.scene_count) > 1) rows.push(["Scenes", String(metadata.scene_count)]);
  for (const [label, value] of rows) {
    const row = document.createElement("div");
    row.className = "mb-1";
    const name = document.createElement("div");
    name.className = "text-muted";
    name.textContent = label;
    const text = document.createElement("div");
    text.className = label === "Asset" ? "font-mono break-all line-clamp-3" : "break-words";
    text.textContent = value || "—";
    if (value) text.title = String(value);
    row.append(name, text);
    card.append(row);
  }
  const button = document.createElement("button");
  button.type = "button";
  button.className = "mt-1 w-full px-2 py-1 bg-brass text-ink border border-brass rounded cursor-pointer";
  button.textContent = "Complete metadata";
  button.setAttribute("aria-haspopup", "dialog");
  button.setAttribute("aria-controls", "metadata-dialog");
  button.addEventListener("click", () => openMetadata(metadata));
  card.append(button);
  const dialog = document.getElementById("metadata-dialog");
  if (dialog && !dialog.classList.contains("hidden")) openMetadata(metadata);
}

function hideMetadata() {
  const card = document.getElementById("imagery-meta");
  if (card) {
    card.classList.add("hidden");
    card.replaceChildren();
  }
  closeMetadata();
}

function openMetadata(metadata) {
  const dialog = document.getElementById("metadata-dialog");
  const pre = document.getElementById("metadata-json");
  const close = document.getElementById("metadata-close");
  if (!dialog || !pre) return;
  pre.textContent = JSON.stringify(metadata, null, 2);
  dialog.classList.remove("hidden");
  dialog.setAttribute("aria-hidden", "false");
  if (close) close.focus();
}

function closeMetadata() {
  const dialog = document.getElementById("metadata-dialog");
  if (!dialog || dialog.classList.contains("hidden")) return;
  dialog.classList.add("hidden");
  dialog.setAttribute("aria-hidden", "true");
}

function bindMetadataDialog() {
  const dialog = document.getElementById("metadata-dialog");
  const close = document.getElementById("metadata-close");
  if (!dialog || !close || dialog.dataset.bound === "1") return;
  dialog.dataset.bound = "1";
  close.addEventListener("click", closeMetadata);
  dialog.addEventListener("click", (event) => {
    if (event.target === dialog) closeMetadata();
  });
  window.addEventListener("keydown", (event) => {
    if (event.key === "Escape") closeMetadata();
  });
}
