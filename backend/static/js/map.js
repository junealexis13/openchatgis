const csrfToken = document.querySelector('meta[name="csrf-token"]')?.content || "";
const HOME = [12.3, 122];
const HOME_ZOOM = 5;
const BASEMAP_KEY = "openchatgis.basemap";
const OPACITY_DEFAULT = 0.85;
const BASEMAPS = [
  {
    id: "osm",
    label: "OpenStreetMap",
    url: "https://tile.openstreetmap.org/{z}/{x}/{y}.png",
    attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>',
    maxZoom: 19,
    reference: true,
  },
  {
    id: "hybrid",
    label: "Google Hybrid",
    url: "https://mt{s}.google.com/vt/lyrs=y&hl=en&x={x}&y={y}&z={z}",
    subdomains: ["0", "1", "2", "3"],
    attribution: "&copy; Google",
    maxZoom: 20,
    reference: false,
  },
  {
    id: "esri",
    label: "Esri Imagery",
    url: "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}",
    attribution: '&copy; <a href="https://www.esri.com/">Esri</a>',
    maxZoom: 19,
    reference: false,
  },
];

function currentTheme() {
  const theme = document.documentElement.dataset.theme;
  return theme === "light" ? "light" : "dark";
}

function boundaryColor() {
  const value = getComputedStyle(document.documentElement).getPropertyValue("--boundary").trim();
  return value || (currentTheme() === "light" ? "#1c1b19" : "#eceae4");
}

export function initMap(element, legendEl) {
  const map = L.map(element, { zoomControl: true, maxZoom: 20 }).setView(HOME, HOME_ZOOM);
  const basemapPane = map.createPane("basemap");
  basemapPane.style.zIndex = "100";

  let basemapLayer = null;
  let activeBasemapId = BASEMAPS[0].id;
  let imageryOpacity = OPACITY_DEFAULT;
  const overlays = [];
  const imageryLayers = [];
  const boundaryLayers = [];
  const downloadButton = document.getElementById("layer-download");
  const csvButton = document.getElementById("layer-csv");
  let activeDownload = null;
  let activeCsv = null;

  function hideDownload() {
    activeDownload = null;
    if (!downloadButton) return;
    downloadButton.classList.add("hidden");
    downloadButton.disabled = false;
    downloadButton.textContent = "Download GeoTIFF";
  }

  function hideCsv() {
    activeCsv = null;
    if (!csvButton) return;
    csvButton.classList.add("hidden");
    csvButton.disabled = false;
    csvButton.textContent = "Download CSV";
  }

  function showCsv(csv) {
    if (!csvButton || !csv || !csv.text) return;
    activeCsv = csv;
    csvButton.textContent = "Download CSV";
    csvButton.disabled = false;
    csvButton.classList.remove("hidden");
  }

  function saveCsv() {
    if (!activeCsv || !csvButton || csvButton.disabled) return;
    const blob = new Blob([activeCsv.text], { type: "text/csv;charset=utf-8" });
    const objectUrl = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = objectUrl;
    link.download = activeCsv.name || "standing-crop.csv";
    document.body.append(link);
    link.click();
    link.remove();
    URL.revokeObjectURL(objectUrl);
  }

  function showDownload(download) {
    if (!downloadButton || !download || !download.url) {
      hideDownload();
      return;
    }
    activeDownload = download;
    const scale = Number(download.scale);
    downloadButton.textContent = scale > 0 ? `Download GeoTIFF · ${scale} m` : "Download GeoTIFF";
    downloadButton.disabled = false;
    downloadButton.classList.remove("hidden");
  }

  async function saveGeoTiff() {
    if (!activeDownload || !downloadButton || downloadButton.disabled) return;
    const saved = activeDownload;
    const label = downloadButton.textContent;
    downloadButton.disabled = true;
    downloadButton.textContent = "Preparing GeoTIFF…";
    try {
      const response = await fetch("/api/geotiff", {
        method: "POST",
        credentials: "same-origin",
        headers: {
          "Content-Type": "application/json",
          "X-CSRFToken": csrfToken,
        },
        body: JSON.stringify({ url: saved.url, name: saved.name }),
      });
      if (!response.ok) throw new Error("download failed");
      const blob = await response.blob();
      const objectUrl = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = objectUrl;
      link.download = saved.name || "map.tif";
      document.body.append(link);
      link.click();
      link.remove();
      URL.revokeObjectURL(objectUrl);
      if (activeDownload === saved) downloadButton.textContent = label;
    } catch (err) {
      if (activeDownload === saved) {
        downloadButton.textContent = "Download failed";
        window.setTimeout(() => {
          if (activeDownload === saved) downloadButton.textContent = label;
        }, 2000);
      }
    } finally {
      if (downloadButton) downloadButton.disabled = false;
    }
  }

  if (downloadButton && downloadButton.dataset.bound !== "1") {
    downloadButton.dataset.bound = "1";
    downloadButton.addEventListener("click", () => {
      saveGeoTiff();
    });
  }

  if (csvButton && csvButton.dataset.bound !== "1") {
    csvButton.dataset.bound = "1";
    csvButton.addEventListener("click", saveCsv);
  }

  function basemapById(id) {
    return BASEMAPS.find((item) => item.id === id) || BASEMAPS[0];
  }

  function syncBasemapFilter() {
    const spec = basemapById(activeBasemapId);
    const darken = Boolean(spec.reference) && currentTheme() === "dark";
    basemapPane.classList.toggle("is-reference", darken);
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
    activeBasemapId = spec.id;
    syncBasemapFilter();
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

  const opacityRoot =
    element.parentElement?.querySelector("#layer-opacity") ||
    (() => {
      const node = document.createElement("div");
      node.id = "layer-opacity";
      node.className = "hidden layer-opacity";
      const corner = element.parentElement?.querySelector(".map-corner") || element;
      corner.appendChild(node);
      return node;
    })();
  opacityRoot.className = "hidden layer-opacity";
  opacityRoot.replaceChildren();

  const opacityLabel = document.createElement("label");
  opacityLabel.className = "layer-opacity-label";
  opacityLabel.htmlFor = "layer-opacity-range";
  opacityLabel.textContent = "Opacity";
  const opacityValue = document.createElement("span");
  opacityValue.className = "layer-opacity-value";
  opacityValue.textContent = String(Math.round(imageryOpacity * 100));
  const opacityInput = document.createElement("input");
  opacityInput.id = "layer-opacity-range";
  opacityInput.type = "range";
  opacityInput.min = "0";
  opacityInput.max = "100";
  opacityInput.step = "1";
  opacityInput.value = String(Math.round(imageryOpacity * 100));
  opacityInput.setAttribute("aria-label", "Layer opacity");
  opacityInput.addEventListener("input", () => {
    setImageryOpacity(Number(opacityInput.value) / 100);
  });
  const opacityHead = document.createElement("div");
  opacityHead.className = "layer-opacity-head";
  opacityHead.append(opacityLabel, opacityValue);
  opacityRoot.append(opacityHead, opacityInput);
  L.DomEvent.disableClickPropagation(opacityRoot);
  L.DomEvent.disableScrollPropagation(opacityRoot);

  function setImageryOpacity(next) {
    imageryOpacity = Math.min(1, Math.max(0, Number(next) || 0));
    const percent = Math.round(imageryOpacity * 100);
    opacityInput.value = String(percent);
    opacityValue.textContent = String(percent);
    for (const layer of imageryLayers) layer.setOpacity(imageryOpacity);
  }

  function syncOpacityControl() {
    if (!imageryLayers.length) {
      opacityRoot.classList.add("hidden");
      return;
    }
    opacityRoot.classList.remove("hidden");
    setImageryOpacity(imageryOpacity);
  }

  function clearOverlays() {
    while (overlays.length) map.removeLayer(overlays.pop());
    imageryLayers.length = 0;
    boundaryLayers.length = 0;
    syncOpacityControl();
    legendEl.classList.add("hidden");
    legendEl.classList.remove("legend-chart");
    legendEl.innerHTML = "";
    hideDownload();
    hideCsv();
    hideMetadata();
  }

  function reset() {
    clearOverlays();
    map.setView(HOME, HOME_ZOOM);
  }

  function outlineStyle(base) {
    return {
      color: boundaryColor(),
      weight: base?.weight ?? 2,
      fill: false,
      opacity: 1,
    };
  }

  function restyleBoundaries() {
    const style = outlineStyle();
    for (const layer of boundaryLayers) {
      if (layer.setStyle) layer.setStyle(style);
    }
  }

  function apply(layer) {
    if (!layer || !layer.type) return;
    if (layer.csv) showCsv(layer.csv);
    if (layer.type === "geojson" && layer.geojson) {
      const group = L.geoJSON(layer.geojson, {
        style: outlineStyle(layer.style),
        onEachFeature(feature, leafletLayer) {
          const name = feature?.properties?.name;
          if (name) leafletLayer.bindPopup(String(name));
        },
      }).addTo(map);
      overlays.push(group);
      boundaryLayers.push(group);
      if (layer.fit && group.getBounds().isValid()) {
        map.fitBounds(group.getBounds(), { padding: [16, 16] });
      }
    }
    if (layer.type === "tile" && layer.url) {
      const tiles = L.tileLayer(layer.url, { opacity: imageryOpacity, maxZoom: 19 });
      let drawn = false;
      tiles.on("tileload", () => {
        if (drawn || !layer.metadata) return;
        drawn = true;
        showMetadata(layer.metadata);
      });
      tiles.addTo(map);
      overlays.push(tiles);
      imageryLayers.push(tiles);
      syncOpacityControl();
      showDownload(layer.download);
      showLegend(legendEl, layer.legend);
      if (layer.metadata) {
        showMetadata(layer.metadata);
        limitMetadata();
      }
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

  function onThemeChange() {
    syncBasemapFilter();
    restyleBoundaries();
  }

  setTimeout(invalidate, 0);
  window.addEventListener("resize", invalidate);
  window.addEventListener("openchatgis:theme", onThemeChange);
  bindMetadataDialog();
  return { apply, clearOverlays, reset, invalidate };
}

function formatHectares(value) {
  const number = Number(value);
  if (!Number.isFinite(number)) return "0";
  if (number >= 10) return Math.round(number).toLocaleString("en-US");
  return number.toFixed(1);
}

function showLegend(legendEl, legend) {
  if (!legend) {
    legendEl.classList.add("hidden");
    return;
  }
  legendEl.classList.remove("hidden");
  legendEl.innerHTML = "";
  const bars = Array.isArray(legend.bars) ? legend.bars : [];
  legendEl.classList.toggle("legend-chart", bars.length > 0);
  const title = document.createElement("div");
  title.textContent = legend.label || "NDVI";
  legendEl.append(title);
  if (Array.isArray(legend.swatches) && legend.swatches.length) {
    legend.swatches.forEach((swatch, index) => {
      const row = document.createElement("div");
      row.className = "legend-swatch";
      const chip = document.createElement("span");
      chip.className = "legend-chip";
      chip.style.background = swatch.color || "#0000ff";
      const name = document.createElement("span");
      name.textContent = swatch.name || "";
      row.append(chip, name);
      legendEl.append(row);
      const bar = bars[index];
      if (!bar) return;
      const track = document.createElement("div");
      track.className = "legend-bar-track";
      const fill = document.createElement("div");
      fill.className = "legend-bar-fill";
      const percent = Number(bar.percent);
      fill.style.width = `${Math.max(0, Math.min(100, Number.isFinite(percent) ? percent : 0))}%`;
      fill.style.background = bar.color || swatch.color || "#0000ff";
      track.append(fill);
      const meta = document.createElement("div");
      meta.className = "legend-bar-meta";
      const shown = Number.isFinite(percent) ? percent.toFixed(1) : "0.0";
      meta.textContent = `${formatHectares(bar.hectares)} ha · ${shown}%`;
      legendEl.append(track, meta);
    });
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
  if (metadata.cloud_percent != null && metadata.cloud_percent !== "") {
    rows.push(["Cloud cover", `${metadata.cloud_percent}%`]);
  }
  if (metadata.max_cloud != null && metadata.max_cloud !== "") {
    rows.push(["Cloud limit", `${metadata.max_cloud}%`]);
  }
  if (typeof metadata.cloud_mask === "boolean") {
    rows.push(["Cloud mask", metadata.cloud_mask ? "On" : "Off"]);
  }
  if (metadata.difference_threshold != null && metadata.difference_threshold !== "") {
    rows.push(["Flood ratio", String(metadata.difference_threshold)]);
  }
  if (metadata.worldcover) rows.push(["Cropland mask", String(metadata.worldcover)]);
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
