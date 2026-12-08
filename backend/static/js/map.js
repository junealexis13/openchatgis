const HOME = [12.3, 122];
const HOME_ZOOM = 5;
const BASEMAP_KEY = "openchatgis.basemap";
const BASEMAPS = [
  {
    id: "osm",
    label: "OpenStreetMap",
    url: "https://tile.openstreetmap.org/{z}/{x}/{y}.png",
    attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>',
    maxZoom: 19,
    dark: true,
  },
  {
    id: "hybrid",
    label: "Google Hybrid",
    url: "https://mt{s}.google.com/vt/lyrs=y&hl=en&x={x}&y={y}&z={z}",
    subdomains: ["0", "1", "2", "3"],
    attribution: "&copy; Google",
    maxZoom: 20,
    dark: false,
  },
  {
    id: "esri",
    label: "Esri Imagery",
    url: "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}",
    attribution: '&copy; <a href="https://www.esri.com/">Esri</a>',
    maxZoom: 19,
    dark: false,
  },
];

export function initMap(element, legendEl) {
  const map = L.map(element, { zoomControl: true, maxZoom: 20 }).setView(HOME, HOME_ZOOM);
  const basemapPane = map.createPane("basemap");
  basemapPane.style.zIndex = "100";
  const beforePane = map.createPane("compare-before");
  const afterPane = map.createPane("compare-after");
  const floodPane = map.createPane("compare-flood");
  beforePane.style.zIndex = "200";
  afterPane.style.zIndex = "210";
  floodPane.style.zIndex = "320";
  floodPane.style.pointerEvents = "none";

  let basemapLayer = null;
  let compare = null;

  function basemapById(id) {
    return BASEMAPS.find((item) => item.id === id) || BASEMAPS[0];
  }

  function setBasemap(id) {
    const spec = basemapById(id);
    if (basemapLayer) map.removeLayer(basemapLayer);
    basemapLayer = L.tileLayer(spec.url, {
      attribution: spec.attribution,
      subdomains: spec.subdomains || "abc",
      maxZoom: spec.maxZoom,
      pane: "basemap",
      referrerPolicy: "strict-origin-when-cross-origin",
    }).addTo(map);
    basemapPane.classList.toggle("is-reference", Boolean(spec.dark));
    try {
      localStorage.setItem(BASEMAP_KEY, spec.id);
    } catch (err) {
      /* preference stays for this page load */
    }
    return spec.id;
  }

  const savedBasemap = (() => {
    try {
      return localStorage.getItem(BASEMAP_KEY);
    } catch (err) {
      return "";
    }
  })();
  setBasemap(savedBasemap);

  const BasemapControl = L.Control.extend({
    options: { position: "topright" },
    onAdd() {
      const wrap = L.DomUtil.create("div", "basemap-control");
      const select = L.DomUtil.create("select", "", wrap);
      select.setAttribute("aria-label", "Basemap");
      for (const spec of BASEMAPS) {
        const option = L.DomUtil.create("option", "", select);
        option.value = spec.id;
        option.textContent = spec.label;
      }
      select.value = basemapById(savedBasemap).id;
      L.DomEvent.disableClickPropagation(wrap);
      L.DomEvent.disableScrollPropagation(wrap);
      select.addEventListener("change", () => {
        select.value = setBasemap(select.value);
      });
      return wrap;
    },
  });
  map.addControl(new BasemapControl());

  const overlays = [];

  function layoutCompare() {
    if (!compare) return;
    const ratio = compare.ratio;
    const percent = ratio * 100;
    beforePane.style.clipPath = `inset(0 ${100 - percent}% 0 0)`;
    afterPane.style.clipPath = `inset(0 0 0 ${percent}%)`;
    floodPane.style.clipPath = `inset(0 0 0 ${percent}%)`;
    compare.divider.style.left = `${percent}%`;
    compare.beforeTag.style.left = `max(52px, calc(${percent}% - 78px))`;
    compare.afterTag.style.left = `min(calc(100% - 72px), calc(${percent}% + 16px))`;
    compare.divider.setAttribute("aria-valuenow", String(Math.round(percent)));
  }

  function setCompareRatio(next) {
    if (!compare) return;
    compare.ratio = Math.min(1, Math.max(0, next));
    layoutCompare();
  }

  function clearCompare() {
    if (compare) {
      for (const layer of compare.layers) map.removeLayer(layer);
      compare.root.remove();
      compare = null;
    }
    beforePane.style.clipPath = "";
    afterPane.style.clipPath = "";
    floodPane.style.clipPath = "";
  }

  function showCompare(layer) {
    clearCompare();
    const layers = [
      L.tileLayer(layer.before_url, { pane: "compare-before", maxZoom: 19 }),
      L.tileLayer(layer.after_url, { pane: "compare-after", maxZoom: 19 }),
    ];
    if (layer.overlay_url) {
      const flood = L.tileLayer(layer.overlay_url, {
        pane: "compare-flood",
        opacity: 1,
        maxZoom: 19,
        zIndex: 320,
      });
      flood.setZIndex(320);
      layers.push(flood);
    }
    for (const item of layers) item.addTo(map);

    const root = document.createElement("div");
    root.className = "compare-ui";
    const beforeTag = document.createElement("span");
    beforeTag.className = "compare-tag compare-tag-before";
    beforeTag.textContent = "Before";
    const afterTag = document.createElement("span");
    afterTag.className = "compare-tag compare-tag-after";
    afterTag.textContent = "After";
    const divider = document.createElement("div");
    divider.className = "compare-divider";
    divider.tabIndex = 0;
    divider.setAttribute("role", "slider");
    divider.setAttribute("aria-label", "Compare before and after");
    divider.setAttribute("aria-valuemin", "0");
    divider.setAttribute("aria-valuemax", "100");
    divider.setAttribute("aria-valuenow", "50");
    const grip = document.createElement("span");
    grip.className = "compare-grip";
    divider.appendChild(grip);
    root.append(beforeTag, afterTag, divider);
    element.appendChild(root);

    compare = { layers, root, divider, beforeTag, afterTag, ratio: 0.5 };
    layoutCompare();

    const ratioFromEvent = (event) => {
      const rect = element.getBoundingClientRect();
      if (!rect.width) return;
      setCompareRatio((event.clientX - rect.left) / rect.width);
    };
    divider.addEventListener("pointerdown", (event) => {
      event.preventDefault();
      event.stopPropagation();
      divider.setPointerCapture(event.pointerId);
      ratioFromEvent(event);
    });
    divider.addEventListener("pointermove", (event) => {
      if (!divider.hasPointerCapture(event.pointerId)) return;
      event.preventDefault();
      ratioFromEvent(event);
    });
    divider.addEventListener("keydown", (event) => {
      const step = event.shiftKey ? 0.1 : 0.02;
      if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
      event.preventDefault();
      event.stopPropagation();
      setCompareRatio(compare.ratio + (event.key === "ArrowRight" ? step : -step));
    });
    L.DomEvent.disableClickPropagation(divider);
    L.DomEvent.disableScrollPropagation(root);
  }

  function clearOverlays() {
    while (overlays.length) map.removeLayer(overlays.pop());
    clearCompare();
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
    if (layer.type === "compare" && layer.before_url && layer.after_url) {
      showCompare(layer);
      showLegend(legendEl, layer.legend);
      if (layer.metadata) showMetadata(layer.metadata);
      limitMetadata();
      return;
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

  function limitMetadata() {
    const card = document.getElementById("imagery-meta");
    if (!card) return;
    const height = element.clientHeight || 0;
    if (height > 0) card.style.maxHeight = Math.round(height * 0.3) + "px";
  }

  function invalidate() {
    map.invalidateSize();
    limitMetadata();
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
  legendEl.classList.remove("hidden");
  legendEl.innerHTML = "";
  const title = document.createElement("div");
  title.textContent = legend.label || "NDVI";
  legendEl.append(title);
  if (Array.isArray(legend.swatches) && legend.swatches.length) {
    for (const swatch of legend.swatches) {
      const row = document.createElement("div");
      row.className = "legend-swatch";
      const chip = document.createElement("span");
      chip.className = "legend-chip";
      chip.style.background = swatch.color || "#0000ff";
      const name = document.createElement("span");
      name.textContent = swatch.name || "";
      row.append(chip, name);
      legendEl.append(row);
    }
    return;
  }
  const colors = (legend.colors || []).join(", ");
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
  legendEl.append(bar, ticks);
}

function showMetadata(metadata) {
  const card = document.getElementById("imagery-meta");
  if (!card || !metadata) return;
  const mapEl = document.getElementById("map");
  if (mapEl && mapEl.clientHeight > 0) {
    card.style.maxHeight = Math.round(mapEl.clientHeight * 0.3) + "px";
  }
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
  if (metadata.difference_threshold != null && metadata.difference_threshold !== "") {
    rows.push(["Flood ratio", String(metadata.difference_threshold)]);
  }
  if (metadata.orbit) rows.push(["Orbit", String(metadata.orbit)]);
  if (metadata.permanent_water) rows.push(["Permanent water", "Removed"]);
  if (metadata.slope) rows.push(["Slope", "Below 5° kept"]);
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
