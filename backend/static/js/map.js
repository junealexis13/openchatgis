export function initMap(element, legendEl) {
  const map = L.map(element, { zoomControl: true }).setView([12.3, 122], 6);
  L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
    attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>',
    referrerPolicy: "strict-origin-when-cross-origin",
    maxZoom: 19,
  }).addTo(map);

  const overlays = [];

  function clearOverlays() {
    while (overlays.length) map.removeLayer(overlays.pop());
    legendEl.classList.add("hidden");
    legendEl.innerHTML = "";
  }

  function apply(layer) {
    if (!layer || !layer.type) return;
    if (layer.type === "geojson" && layer.geojson) {
      const group = L.geoJSON(layer.geojson, {
        style: layer.style || { color: "#222", weight: 2, fill: false },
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
      overlays.push(L.tileLayer(layer.url, { opacity: 0.85, maxZoom: 19 }).addTo(map));
      showLegend(legendEl, layer.legend);
    }
  }

  function invalidate() {
    map.invalidateSize();
  }

  setTimeout(invalidate, 0);
  window.addEventListener("resize", invalidate);
  return { apply, clearOverlays, invalidate };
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
  bar.className = "bar";
  bar.style.background = `linear-gradient(to right, ${colors})`;
  const ticks = document.createElement("div");
  ticks.className = "ticks";
  const min = document.createElement("span");
  const max = document.createElement("span");
  min.textContent = legend.min;
  max.textContent = legend.max;
  ticks.append(min, max);
  legendEl.append(title, bar, ticks);
}
