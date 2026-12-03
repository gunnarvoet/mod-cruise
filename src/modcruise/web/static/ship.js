// The shipboard page: the map with editing off, the saved plan, the live ship, and
// the projected schedule. Read-only; the edit link leads to the editor.

import { api } from "./api.js";
import { createMap } from "./map.js";
import { ageLine, attachLive, createLiveState, leavingFirstPort } from "./live.js";
import { syncFeatureLayers } from "./layersync.js";
import { formatLat, formatLon } from "./geo.js";
import { createGridLayers, renderGridRows, throttled } from "./gridlayers.js";
import { createTrackLayers, renderTrackRows, TRACK_TICK_MS, typingIn } from "./tracklayers.js";
import { installColumns } from "./columns.js";
import { infoAnchor, itemInfo } from "./iteminfo.js";
import { fmtClock } from "./items.js";

window.__errors = [];
window.__renders = 0;
document.addEventListener("modcruise:render", () => {
  window.__renders += 1;
});
window.addEventListener("error", (ev) => window.__errors.push(ev.message));
window.addEventListener("unhandledrejection", (ev) => window.__errors.push(String(ev.reason)));

const $ = (id) => document.getElementById(id);

function pref(key, fallback) {
  try {
    return localStorage.getItem(`modcruise:ship:${key}`) ?? fallback;
  } catch (e) {
    return fallback;
  }
}
function setPref(key, value) {
  try {
    localStorage.setItem(`modcruise:ship:${key}`, value);
  } catch (e) {
    // private window: the choice lasts for this page only
  }
}

const prefs = {
  layout: pref("layout", "column") === "strip" ? "strip" : "column",
  coords: pref("coords", "dm") === "decimal" ? "decimal" : "dm",
  follow: pref("follow", "0") === "1",
};
document.documentElement.dataset.layout = prefs.layout;

const cruise = await api.getCruise();
const manifest = cruise.manifest ?? {
  box: [-180, 180, -60, 60],
  max_zoom: 6,
  contour_interval_m: 200,
  thick_contours_m: [1000, 2000, 3000, 4000],
  shore_contour_m: 100,
  colormap: "Blues_r",
};
const handle = createMap($("map"), manifest, { editable: false });
installColumns({
  doc: document,
  grid: $("ship"),
  mapEl: $("map"),
  map: handle.map,
  storage: window.localStorage,
  specs: [{ name: "status", side: "right", width: 470 }],
});
const live = createLiveState({
  staleAfterS: cruise.config.feed?.stale_after_s ?? 60,
  logIntervalS: cruise.config.feed?.log_interval_s ?? 10,
});
live.setFollow(prefs.follow);
window.shipPage = { handle, live, cruise };

api.colormaps().then((maps) => {
  if (maps[manifest.colormap]) handle.setColormap(maps[manifest.colormap]);
});

// ----- plan and layers --------------------------------------------------

let plan = null;
let result = null;
const layerState = { track: true, contours: true, plan: true, features: {} };
let storage = null;
try {
  storage = window.localStorage;
} catch (e) {
  // private window: grid choices last for this page only
}
const grids = createGridLayers({ handle, storage });
// track layers are clipped to the page clock: replay time in a replay
const tracks = createTrackLayers({
  handle,
  storage,
  fetchData: api.trackData,
  now: () => live.now().getTime() / 1000,
});
window.shipPage.tracks = tracks;
const featureStamps = {}; // features layer name -> manifest stamp last fetched

async function loadPlan() {
  plan = await api.getPlan();
  result = await api.compute(plan);
  render();
}

// `listing` is the /api/layers object, fetched on boot and carried by every layers event.
async function loadLayers(listing) {
  listing ??= await api.layers();
  grids.apply(listing);
  // the rows show the new data's range once it is drawn, or the fetch's error
  tracks.apply(listing).then(renderTrackRowsQuiet).catch(trackError);
  for (const l of listing.layers ?? []) {
    if (l.kind === "features" && !(l.name in layerState.features)) layerState.features[l.name] = true;
  }
  // a layers event fires on every grid change; a features layer is fetched again only
  // when its manifest stamp moved, and the stamp is recorded after a successful fetch
  const names = await syncFeatureLayers(listing.layers, featureStamps, {
    fetchLayer: api.getLayer,
    apply: (l, fc) => {
      handle.setFeatureLayer(l.name, fc, l.style ?? {});
      handle.setLayerVisible(`feat-${l.name}`, layerState.features[l.name]);
    },
    onError: (l, e) => window.__errors.push(`layer ${l.name}: ${e.message}`),
  });
  for (const name of Object.keys(layerState.features)) {
    if (!names.has(name)) {
      handle.setFeatureLayer(name, null);
      delete layerState.features[name];
      delete featureStamps[name];
    }
  }
  renderToggles();
}

// ----- rendering --------------------------------------------------------

const hhmmss = (iso) => (iso ? iso.slice(11, 19) : "");

// " · 06:32 local" from an ISO UTC string and the cruise's ship-time offset;
// empty without an offset, where local and UTC are the same.
const UTC_OFFSET_H = cruise.config.utc_offset_hours ?? 0;
function local(iso) {
  if (!iso || !UTC_OFFSET_H) return "";
  return ` · ${fmtClock(new Date(Date.parse(iso) + UTC_OFFSET_H * 3600000).toISOString())} local`;
}

function dayLabel(iso, nowIso) {
  if (!iso) return "";
  return iso.slice(0, 10) === nowIso.slice(0, 10) ? "" : `${iso.slice(8, 10)} `;
}

function countdownText(ms) {
  const total = Math.max(0, Math.round(ms / 60000));
  const h = Math.floor(total / 60);
  const m = total % 60;
  return h ? `${h} h ${String(m).padStart(2, "0")} min` : `${m} min`;
}

function workSummary(item) {
  if (!item) return "";
  if (item.kind === "station") {
    const kinds = (item.work ?? []).map((w) => (w.kind === "custom" ? w.label || "custom" : w.kind.toUpperCase()));
    return kinds.join("+") || "station";
  }
  if (item.kind === "mooring") return `mooring ${item.action}`;
  if (item.kind === "tow") return item.towed === false ? "line" : "tow";
  if (item.kind === "weather") return "weather";
  return item.kind;
}

function renderClock() {
  const nowIso = live.nowIso();
  $("clock").textContent = `${hhmmss(nowIso)} UTC${local(nowIso)}`;
  const ageEl = $("age");
  const line = ageLine({
    ageS: live.ageS(),
    stale: live.stale(),
    feedError: live.feedError,
    feedLabel: live.feed?.label,
  });
  ageEl.textContent = line.text;
  ageEl.className = line.cls;
  const proj = live.projection;
  if (proj?.state === "transit" && proj.eta && !live.stale()) {
    $("countdown").textContent = countdownText(Date.parse(proj.eta) - live.now().getTime());
  } else if (leavingFirstPort(proj, plan)) {
    const row = proj.rows.find((r) => r.item_id === proj.target_id);
    if (row) $("countdown").textContent = countdownText(Date.parse(row.depart) - live.now().getTime());
  }
}

let depthText = "";
let depthLookupAt = 0;
async function refreshDepth() {
  const rec = live.record;
  if (!rec) return;
  if (rec.depth_m != null) {
    depthText = `${Math.round(rec.depth_m)} m`;
    return;
  }
  const t = Date.now();
  if (t - depthLookupAt < 30000) return;
  depthLookupAt = t;
  try {
    const d = await api.depth(rec.lat, rec.lon);
    depthText = d.depth == null ? "" : `${Math.round(d.depth)} m (${d.grid})`;
  } catch (e) {
    depthText = "";
  }
}

// The position block alone: redrawn on every fix. The rest of the page depends on the
// projection and the plan, which change far less often, so a 1 Hz feed no longer
// rebuilds the table (and loses the reader's text selection) each second. The ship
// marker is drawn by attachLive in live.js; the countdown and age by renderClock.
function renderPosition() {
  const rec = live.record;
  if (rec) {
    $("pos").textContent = `${formatLat(rec.lat, prefs.coords)}\n${formatLon(rec.lon, prefs.coords)}`;
    const parts = [];
    if (rec.sog_kn != null) parts.push(`${rec.sog_kn.toFixed(1)} kn`);
    if (rec.heading != null) parts.push(`hdg ${Math.round(rec.heading)}°`);
    else if (rec.cog != null) parts.push(`cog ${Math.round(rec.cog)}°`);
    if (depthText) parts.push(depthText);
    $("motion").textContent = parts.join(" · ") || "–";
  } else {
    $("pos").textContent = "–";
    $("motion").textContent = "–";
  }
}

function render() {
  const nowIso = live.nowIso();
  const rec = live.record;
  const proj = live.projection;
  const items = new Map((plan?.items ?? []).map((it) => [it.id, it]));

  renderPosition();

  // next block
  const target = proj?.target_id ? items.get(proj.target_id) : null;
  const cd = $("countdown");
  cd.className = "big";
  if (!proj || proj.error) {
    $("next").textContent = "Next";
    cd.textContent = proj?.error ? "plan cannot be scheduled" : "–";
    $("eta").textContent = proj?.error ?? "";
  } else if (proj.state === "done" || !target) {
    $("next").textContent = "Next";
    cd.textContent = "plan complete";
    $("eta").textContent = "";
  } else {
    $("next").textContent = `Next: ${target.name} · ${workSummary(target)}`;
    const row = proj.rows.find((r) => r.item_id === target.id);
    if (leavingFirstPort(proj, plan) && row) {
      // the first port: count down to its departure
      $("next").textContent = `Next: leave ${target.name}`;
      cd.textContent = countdownText(Date.parse(row.depart) - live.now().getTime());
      $("eta").textContent = `departure ${fmtClock(row.depart)} UTC${local(row.depart)}`;
    } else if (proj.state === "transit") {
      if (proj.eta && rec && !live.stale()) {
        cd.textContent = countdownText(Date.parse(proj.eta) - live.now().getTime());
        const dist = proj.distance_nm == null ? "" : ` · ${proj.distance_nm.toFixed(1)} nm to go`;
        $("eta").textContent = `ETA ${fmtClock(proj.eta)} UTC${local(proj.eta)}${dist}`;
      } else if (proj.eta && live.stale()) {
        cd.textContent = countdownText(Date.parse(proj.eta) - live.now().getTime());
        $("eta").textContent = `ETA ${fmtClock(proj.eta)} UTC${local(proj.eta)} from the last fix`;
      } else {
        cd.textContent = row ? `planned ${fmtClock(row.arrive)}` : "–";
        $("eta").textContent = "no position: planned times";
      }
    } else if (proj.state === "on_station") {
      cd.className = "big inferred";
      cd.textContent = `on station since ${fmtClock(proj.inferred_arrived)} (inferred)`;
      $("eta").textContent = row ? `departure ${fmtClock(row.depart)} UTC${local(row.depart)}` : "";
    } else if (proj.state === "arrived") {
      cd.className = "big inferred";
      cd.textContent = `arrived ${fmtClock(row?.arrive)}`;
      $("eta").textContent = row ? `departure ${fmtClock(row.depart)} UTC${local(row.depart)}` : "";
    }
  }

  // rows
  const table = $("rows");
  table.replaceChildren();
  for (const r of proj?.rows ?? []) {
    const item = items.get(r.item_id);
    const tr = document.createElement("tr");
    tr.dataset.id = r.item_id;
    tr.addEventListener("click", () => openInfo(r.item_id, null));
    const done = r.frozen || r.inferred_departed;
    if (r.item_id === proj.target_id) tr.className = "cur";
    else if (done) tr.className = "done";
    const name = document.createElement("td");
    name.textContent = r.name;
    const work = document.createElement("td");
    work.textContent = workSummary(item);
    const time = document.createElement("td");
    time.className = "time";
    time.textContent = `${dayLabel(r.arrive, nowIso)}${fmtClock(r.arrive)}`;
    const extra = document.createElement("td");
    if (done && r.inferred_departed) {
      extra.className = "inf";
      extra.textContent = `left ${fmtClock(r.depart)} (inferred)`;
    } else if (done) {
      extra.className = "inf";
      extra.textContent = `left ${fmtClock(r.depart)}`;
    } else if (r.delta_hours > 0.05) {
      extra.className = "late";
      extra.textContent = `+${countdownText(r.delta_hours * 3600000)}`;
    }
    tr.append(name, work, time, extra);
    table.append(tr);
  }
  const endEl = $("end");
  if (proj?.end) {
    const m = proj.margin_hours;
    const margin = m == null ? "" : ` · margin ${m >= 0 ? "+" : "−"}${countdownText(Math.abs(m) * 3600000)}`;
    endEl.textContent = `end ${dayLabel(proj.end, nowIso)}${fmtClock(proj.end)} UTC${local(proj.end)}${margin}`;
    endEl.className = m != null && m < 0 ? "late" : "dim";
  } else {
    endEl.textContent = "";
  }

  // foot
  const meta = plan?.meta;
  $("version").textContent = meta
    ? `plan v${meta.version} · saved ${meta.saved_at.slice(0, 16).replace("T", " ")} UTC by ${meta.author}`
    : "plan v?";

  // map: the saved plan drawn with the projection's done flags, the target highlighted
  if (plan) {
    const drawResult = proj && !proj.error ? { rows: proj.rows, violations: result?.violations ?? [] } : result;
    handle.setPlan(plan, drawResult, new Set(proj?.target_id ? [proj.target_id] : []));
  }
  refreshInfo();
  renderClock();
  $("follow").classList.toggle("on", live.follow);
  document.dispatchEvent(new CustomEvent("modcruise:render"));
}

function chip(label, on, onClick, title) {
  const b = document.createElement("button");
  b.textContent = label;
  if (on) b.className = "on";
  if (title) b.title = title;
  b.addEventListener("click", onClick);
  return b;
}

function renderToggles() {
  const layers = $("layers");
  layers.replaceChildren(
    chip("track", layerState.track, () => {
      layerState.track = !layerState.track;
      handle.setLayerVisible("track", layerState.track);
      renderToggles();
    }),
    chip("contours", layerState.contours, () => {
      layerState.contours = !layerState.contours;
      handle.setLayerVisible("contours", layerState.contours);
      renderToggles();
    }),
    chip("plan", layerState.plan, () => {
      layerState.plan = !layerState.plan;
      handle.setLayerVisible("plan", layerState.plan);
      renderToggles();
    }, "stations, moorings, tows and route of the plan"),
  );
  for (const [name, on] of Object.entries(layerState.features)) {
    layers.append(
      chip(name, on, () => {
        layerState.features[name] = !on;
        handle.setLayerVisible(`feat-${name}`, !on);
        renderToggles();
      }),
    );
  }
  renderGridRows(document, $("grid-rows"), grids, { onChange: renderToggles });
  renderTrackRowsQuiet();
  const view = $("view");
  const theme = document.documentElement.dataset.theme === "light" ? "light" : "dark";
  view.replaceChildren(
    chip("column", prefs.layout === "column", () => setLayout("column")),
    chip("strip", prefs.layout === "strip", () => setLayout("strip")),
    chip("dark", theme === "dark", () => setTheme("dark")),
    chip("light", theme === "light", () => setTheme("light")),
    chip("dm", prefs.coords === "dm", () => setCoords("dm")),
    chip("decimal", prefs.coords === "decimal", () => setCoords("decimal")),
  );
}

// Redraw the track rows unless the viewer is typing in one of them (a fixed range or
// the near-ship hours), which a redraw would interrupt. A change in a track row, and
// the blur of its inputs, redraw the track rows only: a grid row redrawn under the
// pointer would lose a click or close an open select.
function renderTrackRowsQuiet() {
  const box = $("track-rows");
  if (typingIn(box, document.activeElement)) return;
  renderTrackRows(document, box, tracks, { onChange: renderTrackRowsQuiet });
}
function trackError(e) {
  window.__errors.push(`track layers: ${e?.message ?? e}`);
}

function setLayout(layout) {
  prefs.layout = layout;
  setPref("layout", layout);
  document.documentElement.dataset.layout = layout;
  renderToggles();
  setTimeout(() => handle.map.resize(), 50);
}
function setTheme(theme) {
  document.documentElement.dataset.theme = theme;
  try {
    localStorage.setItem("modcruise:theme", theme);
  } catch (e) {
    // private window
  }
  renderToggles();
}
function setCoords(fmt) {
  prefs.coords = fmt;
  setPref("coords", fmt);
  renderToggles();
  render();
}

$("follow").addEventListener("click", () => {
  live.setFollow(!live.follow);
  setPref("follow", live.follow ? "1" : "0");
  if (live.follow && live.record) handle.map.easeTo({ center: [live.record.lon, live.record.lat] });
  render();
});
$("fit").addEventListener("click", () => handle.fitAll(plan, live.record));
for (const ev of ["dragstart", "wheel"]) {
  handle.map.on(ev, () => {
    setPref("follow", "0");
    $("follow").classList.remove("on");
  });
}

// ----- item info ----------------------------------------------------------
// A click on an item on the map, or on its row in the Then list, opens a popup with
// its details. A row click also centers the map on the item, which stops follow.

let infoId = null;

function scheduleRow(id) {
  const proj = live.projection;
  const rows = proj && !proj.error ? proj.rows : (result?.rows ?? []);
  return rows.find((r) => r.item_id === id) ?? null;
}

function infoNode(item) {
  const info = itemInfo(item, scheduleRow(item.id), plan.params, { coords: prefs.coords, utcOffsetH: UTC_OFFSET_H });
  const box = document.createElement("div");
  const h = document.createElement("h4");
  h.textContent = info.title;
  const dl = document.createElement("dl");
  for (const [label, text] of info.lines) {
    const dt = document.createElement("dt");
    dt.textContent = label;
    const dd = document.createElement("dd");
    dd.textContent = text;
    dl.append(dt, dd);
  }
  box.append(h, dl);
  return box;
}

// `at` is the clicked [lat, lon] for a map click, null to use the item's anchor and pan.
function openInfo(id, at) {
  const item = plan?.items.find((it) => it.id === id);
  const anchor = item && (at ?? infoAnchor(item, scheduleRow(id)));
  if (!anchor) return;
  infoId = id;
  handle.showPopup(anchor[0], anchor[1], infoNode(item), () => {
    infoId = null;
  });
  if (!at) {
    live.userMoved();
    setPref("follow", "0");
    $("follow").classList.remove("on");
    handle.map.easeTo({ center: [anchor[1], anchor[0]] });
  }
}

// Keeps an open popup current with the projection, and closes it when a new plan
// version drops the item.
function refreshInfo() {
  if (!infoId) return;
  const item = plan?.items.find((it) => it.id === infoId);
  if (item) {
    handle.setPopupContent(infoNode(item));
  } else {
    infoId = null;
    handle.closePopup();
  }
}

handle.on("select", ({ id, lngLat }) => {
  if (id) openInfo(id, [lngLat.lat, lngLat.lng]);
});

// ----- layer value readout ----------------------------------------------
// The track segment under the cursor is read from the map at once; the grids take one
// request for every visible grid layer, at most five a second, and the last response
// wins, so a slow earlier answer never overwrites a newer one.

let readoutSeq = 0;
const updateReadout = throttled((ev) => {
  const el = $("grid-readout");
  const trackText = tracks.readout(handle.trackFeatureAt(ev.point));
  const show = (text) => {
    el.textContent = text;
    el.hidden = !text;
    if (!text) return;
    // to the left of the cursor where the text would run past the map's right edge
    const right = ev.point.x + 14 + el.offsetWidth > $("map").clientWidth;
    el.style.left = `${right ? Math.max(0, ev.point.x - 14 - el.offsetWidth) : ev.point.x + 14}px`;
    el.style.top = `${ev.point.y + 14}px`;
  };
  const sel = grids.visibleSel();
  const seq = ++readoutSeq;
  if (!sel) {
    show(trackText);
    return;
  }
  const { lat, lng } = ev.lngLat;
  api
    .layerValues(lat, lng, sel)
    .then((values) => {
      if (seq !== readoutSeq) return;
      show([trackText, grids.readout(values)].filter(Boolean).join(" · "));
    })
    .catch(() => {});
}, 200);
handle.on("mousemove", updateReadout);
handle.on("mouseout", () => {
  updateReadout.cancel();
  readoutSeq += 1;
  $("grid-readout").hidden = true;
});

// ----- boot -------------------------------------------------------------

attachLive(handle, live, { banner: $("live-banner") });
live.on("position", () => {
  refreshDepth().then(renderPosition);
});
live.on("projection", render);
live.on("stale", render);
setInterval(() => {
  live.tick();
  renderClock();
}, 1000);
// the track layers' clip and range follow the clock every few seconds, so the line keeps
// up with the ship in a fast replay too, and a failed fetch is retried; an open select is
// left be, since a redraw would close it
function tickTracks() {
  const box = $("track-rows");
  const busy = () => box.contains(document.activeElement) && document.activeElement.tagName === "SELECT";
  tracks
    .tick()
    .then(() => busy() || renderTrackRowsQuiet())
    .catch(trackError);
  if (!busy()) renderTrackRowsQuiet();
}
setInterval(tickTracks, TRACK_TICK_MS);

await loadPlan();
await loadLayers();
live.applySnapshot(await api.live());
tracks.tick(); // the clip now follows the server clock, not this machine's
if (!live.record) handle.fitAll(plan, null);
api.events({
  version: () => loadPlan(),
  position: (ev) => live.applyPosition(ev),
  projection: (ev) => live.applyProjection(ev),
  layers: (listing) => loadLayers(listing),
});
renderToggles();
render();
