// Wiring for the editor page. Task 7 state: shows the basemap from a manifest
// fetched from /basemap/manifest.json when present, else from built-in
// Madeira defaults, with the layer toggles and the contour interval field.

import { createMap } from "./map.js";

// Script errors land in the readout, so a broken page says why instead of staying dark.
window.__errors = [];
function showError(text) {
  window.__errors.push(text);
  const el = document.getElementById("readout");
  if (el) el.textContent = `error: ${text}`;
}
window.addEventListener("error", (ev) => showError(ev.message));
window.addEventListener("unhandledrejection", (ev) => showError(String(ev.reason)));

const FALLBACK_MANIFEST = {
  box: [-17.6, -16.0, 32.0, 33.4],
  max_zoom: 14,
  global_max_zoom: 6,
  contour_interval_m: 200,
  thick_contours_m: [1000, 2000, 3000, 4000],
  shore_contour_m: 100,
  colormap: "Blues_r",
};

async function loadManifest() {
  try {
    const r = await fetch("/basemap/manifest.json");
    if (r.ok) return await r.json();
  } catch (e) {
    /* fall through to the defaults */
  }
  return FALLBACK_MANIFEST;
}

const manifest = await loadManifest();
const handle = createMap(document.getElementById("map"), manifest, { editable: true });
window.mapHandle = handle;

document.getElementById("contour-interval").value = manifest.contour_interval_m;
document.getElementById("contour-interval").addEventListener("change", (ev) => {
  const v = Number(ev.target.value);
  if (v > 0) handle.setContourInterval(v);
});
for (const box of document.querySelectorAll("#layers input[type=checkbox]")) {
  box.addEventListener("change", () => handle.setLayerVisible(box.dataset.layer, box.checked));
}

const readout = document.getElementById("readout");
handle.map.on("mousemove", (ev) => {
  const { lat, lng } = ev.lngLat;
  readout.textContent = `${lat.toFixed(4)}  ${lng.toFixed(4)}  z${handle.map.getZoom().toFixed(1)}`;
});
