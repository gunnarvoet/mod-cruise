// Wiring for the editor page: loads the cruise and the plan, keeps the state,
// calls compute after every edit, and renders the three columns and the map.

import { api } from "./api.js";
import { createMap } from "./map.js";
import { createState } from "./state.js";
import { renderSchedule } from "./schedule.js";
import { renderDiff, renderItemPanel, renderParams, renderVersions } from "./panels.js";
import { destination } from "./geo.js";
import { itemPositions, newItem } from "./items.js";
import { createComputeQueue } from "./gate.js";
import { renderBudget } from "./budget.js";
import { openImportDialog } from "./importer.js";
import { attachLive, createLiveState, isTypingIn, shouldDeferRender } from "./live.js";
import { createGridLayers, renderGridRows, throttled } from "./gridlayers.js";
import { createTrackLayers, renderTrackRows, TRACK_TICK_MS, typingIn } from "./tracklayers.js";
import { installColumns } from "./columns.js";
import { syncFeatureLayers } from "./layersync.js";

// Script errors land in the readout, so a broken page says why instead of staying dark.
window.__errors = [];
function showError(text) {
  window.__errors.push(text);
  const el = document.getElementById("readout");
  if (el) el.textContent = `error: ${text}`;
}
window.addEventListener("error", (ev) => showError(ev.message));
window.addEventListener("unhandledrejection", (ev) => showError(String(ev.reason)));

const $ = (id) => document.getElementById(id);

const cruise = await api.getCruise();
const manifest = cruise.manifest ?? {
  box: [-180, 180, -60, 60],
  max_zoom: 6,
  contour_interval_m: 200,
  thick_contours_m: [1000, 2000, 3000, 4000],
  shore_contour_m: 100,
  colormap: "Blues_r",
};
const handle = createMap($("map"), manifest, { editable: true });
const state = createState({ storage: window.localStorage, cruiseId: cruise.config.cruise_id });
// The live ship: position, projection, and the server clock for the "now" actions.
const live = createLiveState({
  staleAfterS: cruise.config.feed?.stale_after_s ?? 60,
  logIntervalS: cruise.config.feed?.log_interval_s ?? 10,
});
window.mapHandle = handle;
installColumns({
  doc: document,
  grid: $("app"),
  mapEl: $("map"),
  map: handle.map,
  storage: window.localStorage,
  specs: [
    { name: "schedule", side: "left", width: 550 },
    { name: "panels", side: "right", width: 340 },
  ],
});
window.appState = state;

const ui = {
  result: null,
  viewing: null, // version number when a version is open read-only
  compare: null,
  comparePlan: null,
  unlocked: false,
  budgetOpen: false,
  versionsAll: false,
  busy: false,
};

// ----- rendering --------------------------------------------------------

function selectedItem() {
  const id = [...state.selection][0];
  return id ? state.plan.items.find((it) => it.id === id) : null;
}

// skipPanels leaves the item and params panels alone while a field in them is being
// typed; renderStalePanels draws them once the focus has left.
function renderAll({ skipPanels = false } = {}) {
  renderSchedule($("schedule"), state, ui.result, scheduleHandlers, live);
  if (!skipPanels) renderPanels();
  renderDiff($("diff-panel"), state.plan, ui.comparePlan, ui.compare);
  if (ui.budgetOpen) renderBudget($("strip"), ui.result, () => scheduleHandlers.toggleBudget());
  renderVersions($("versions-panel"), cruise, ui, versionHandlers);
  renderActions();
  handle.setPlan(state.plan, ui.result, state.selection);
  if (ui.flashIds?.length) {
    for (const id of ui.flashIds) flashRow(id);
    ui.flashIds = [];
  }
  if (state.readOnly) {
    for (const e of document.querySelectorAll("#item-panel input, #item-panel select, #item-panel button, #params-panel input, #params-panel select, #schedule .sched-foot button")) e.disabled = true;
  }
  document.dispatchEvent(new CustomEvent("modcruise:render"));
}

function renderPanels() {
  renderItemPanel($("item-panel"), state, selectedItem(), ui.result, panelHandlers, live);
  renderParams($("params-panel"), state, ui);
}

const typingPanels = () => isTypingIn(document.activeElement, [$("item-panel"), $("params-panel")]);
function renderStalePanels() {
  if (!ui.panelsStale || shouldDeferRender(document.activeElement, [$("item-panel"), $("params-panel")])) return;
  ui.panelsStale = false;
  renderPanels();
}
// focus moves before focusout settles, so look after the browser has done so
document.addEventListener("focusout", () => setTimeout(renderStalePanels, 0));

// The ship page is the root in ship mode; unsaved edits stay in the browser draft.
const shipMode = cruise.config.mode === "ship";
const viewer = document.createElement("a");
viewer.className = "tool";
viewer.textContent = "viewer";
viewer.href = shipMode ? "/" : "/ship";
viewer.title = "the read-only ship page";
$("nav").append(viewer);
if (shipMode) {
  const out = document.createElement("form");
  out.method = "post";
  out.action = "/logout";
  out.style.display = "contents";
  const b = document.createElement("button");
  b.className = "tool";
  b.type = "submit";
  b.textContent = "log out";
  out.append(b);
  $("nav").append(out);
}

function renderActions() {
  const c = $("actions-panel");
  c.replaceChildren();
  const h = document.createElement("h4");
  h.textContent = `Plan v${state.baseVersion ?? "?"}${state.dirty ? " (unsaved edits)" : ""}${ui.viewing ? ` · viewing v${ui.viewing} read-only` : ""}`;
  c.append(h);
  const tools = document.createElement("div");
  tools.className = "tools";
  const btn = (label, fn, title) => {
    const b = document.createElement("button");
    b.className = "tool";
    b.textContent = label;
    if (title) b.title = title;
    b.addEventListener("click", fn);
    tools.append(b);
    return b;
  };
  btn("undo", () => state.undo(), "Ctrl+Z").disabled = !state.canUndo;
  btn("redo", () => state.redo(), "Ctrl+Shift+Z").disabled = !state.canRedo;
  btn("save", () => save(), "write a new version").disabled = Boolean(ui.viewing);
  if (ui.viewing) btn("back to current", () => loadCurrent());
  btn("snapshot", () => window.editor.snapshot?.(), "download the map view as PNG");
  btn(document.documentElement.dataset.theme === "light" ? "dark" : "light", toggleTheme, "switch the page colors");
  c.append(tools);
  const exp = document.createElement("div");
  exp.className = "tools";
  exp.append("export: ");
  // Exports read the saved plan on disk, so they wait for a save.
  for (const fmt of ["csv", "nc", "geojson", "kml"]) {
    const a = document.createElement("a");
    a.className = state.dirty ? "tool disabled" : "tool";
    a.textContent = fmt;
    if (state.dirty) a.title = "save first: exports read the saved version";
    else a.href = api.exportUrl(fmt, ui.coords ?? "dm");
    exp.append(a);
  }
  const coords = document.createElement("select");
  coords.id = "export-coords";
  for (const f of ["dm", "decimal"]) {
    const o = document.createElement("option");
    o.value = f;
    o.textContent = f;
    coords.append(o);
  }
  coords.value = ui.coords ?? "dm";
  coords.title = "coordinate format in the CSV export";
  coords.addEventListener("change", () => {
    ui.coords = coords.value;
    renderActions();
  });
  exp.append(coords);
  const print = document.createElement("a");
  print.className = "tool";
  print.textContent = "plan of the day";
  print.href = `/pod?day=${podDay(ui.result?.rows ?? [])}`;
  print.target = "_blank";
  exp.append(print);
  c.append(exp);
}

// The plan-of-the-day link opens today's local day while the schedule is
// running, and its first day before the cruise or after it.
function podDay(rows) {
  const off = (cruise.config.utc_offset_hours ?? 0) * 3600000;
  const localDay = (ms) => new Date(ms + off).toISOString().slice(0, 10);
  const times = rows.flatMap((r) => [r.arrive, r.depart]).filter(Boolean).map(Date.parse);
  const today = localDay(Date.now());
  if (!times.length) return today;
  const first = localDay(Math.min(...times));
  const last = localDay(Math.max(...times));
  return today >= first && today <= last ? today : first;
}

// Light and dark theme on <html data-theme>, remembered in the browser. The
// map's colors come from the colormap and stay the same.
function toggleTheme() {
  const next = document.documentElement.dataset.theme === "light" ? "dark" : "light";
  document.documentElement.dataset.theme = next;
  try {
    localStorage.setItem("modcruise:theme", next);
  } catch (e) {
    // private window or blocked storage: the theme lasts for this page only
  }
  renderActions();
}

// ----- compute after every change --------------------------------------

// Labels that never pass the hard-zone gate: imports, restores, loads, and undo.
const UNGATED = ["load", "saved", "undo", "redo", "revert", "select", "import", "restore", "draft"];

// The compute queue: one request in flight, the next edit waits (gate.js has the rules
// and the node tests). The callbacks here are the DOM side of each outcome.
const queue = createComputeQueue({
  compute: (plan) => api.compute(plan),
  snapshot: () => ({ plan: state.plan, depth: state.depth, generation: state.generation }),
  isGated: (label) => !UNGATED.includes(label),
  baseline: () => ui.result?.violations ?? null,
  onResult(result, { superseded }) {
    ui.result = result;
    if (superseded) return; // a newer plan is about to compute: its result is the one to draw
    const typing = typingPanels();
    if (typing) ui.panelsStale = true;
    renderAll({ skipPanels: typing });
  },
  onRefused({ fresh, depth, more }) {
    // the change event this emits lands in the queue and recomputes the reverted plan
    state.revertTo(depth - 1);
    // names from the reverted plan: the pre-edit names; an item the edit added is gone
    // and reads as its id
    const names = [...new Set(fresh.map((v) => `${state.plan.items.find((i) => i.id === v.item_id)?.name ?? v.item_id} inside ${v.zone_name}`))].join(", ");
    banner(`Edit refused: ${names} (hard standoff).${more ? " The edit after it was undone too." : ""}`, 4000);
  },
  onError: (e) => showError(`compute: ${e.message}`),
});
const recompute = (label) => queue.run(label);

state.on("readonly", () => banner(`Viewing v${ui.viewing} read-only. Edits are refused.`, 0, [["back to current", () => loadCurrent()]]));

state.on("change", (ev) => {
  if (ev.label === "select") {
    renderSchedule($("schedule"), state, ui.result, scheduleHandlers, live);
    if (ui.panelsStale && !typingPanels()) {
      // a result arrived while a field had focus: this render covers it, so the
      // focusout handler has nothing left to redraw
      ui.panelsStale = false;
      renderPanels();
    } else {
      renderItemPanel($("item-panel"), state, selectedItem(), ui.result, panelHandlers, live);
    }
    handle.setPlan(state.plan, ui.result, state.selection);
    return;
  }
  recompute(ev.label);
});

// ----- handlers ----------------------------------------------------------

const scheduleHandlers = {
  center: () => handle.center(),
  depthAt: (lat, lon) => api.depth(lat, lon).catch(() => ({ depth: null, grid: null })),
  dropPreview: (id) => api.compute(state.plan, id),
  restartFromNow() {
    const rows = ui.result?.rows ?? [];
    const current = rows.find((r) => !r.frozen && state.plan.items.find((i) => i.id === r.item_id)?.actual?.arrived) ?? rows.find((r) => !r.frozen);
    if (!current) return;
    state.apply("restart from now", (p) => {
      p.anchor = { item_id: current.item_id, depart: live.nowIso() };
    });
  },
  // Fill every empty actual time that the live projection inferred, in one undo step.
  fillInferred() {
    const inferred = live.projection?.inferred ?? {};
    state.apply("fill inferred times", (p) => {
      for (const it of p.items) {
        const inf = inferred[it.id];
        if (!inf) continue;
        it.actual ??= { arrived: null, departed: null };
        if (!it.actual.arrived && inf.arrived) it.actual.arrived = inf.arrived;
        if (!it.actual.departed && inf.departed) it.actual.departed = inf.departed;
      }
    });
  },
  toggleBudget() {
    ui.budgetOpen = !ui.budgetOpen;
    if (!ui.budgetOpen) $("strip").replaceChildren();
    renderAll();
    document.dispatchEvent(new CustomEvent("modcruise:budget", { detail: ui.budgetOpen }));
  },
  openImport() {
    openImportDialog({ state, api, banner });
    document.dispatchEvent(new CustomEvent("modcruise:import"));
  },
};

const panelHandlers = {
  moveTo: (id, lat, lon) => moveItemTo(id, lat, lon),
  now: () => live.nowIso(),
  async refetchDepth(item) {
    const pos = itemPositions(item)[0];
    const d = await api.depth(pos[0], pos[1]);
    state.apply("grid depth", (p) => {
      const it = p.items.find((x) => x.id === item.id);
      it.depth = d.depth;
      it.depth_grid = d.grid;
      it.depth_source = "grid";
    });
  },
  placeAt(itemId, refId, distance, bearing) {
    const ref = state.plan.items.find((x) => x.id === refId);
    const from = itemPositions(ref);
    const [lat, lon] = destination(from[from.length - 1][0], from[from.length - 1][1], bearing, distance);
    moveItemTo(itemId, lat, lon);
  },
  duplicate(id) {
    const src = state.plan.items.find((x) => x.id === id);
    const copy = structuredClone(src);
    const fresh = newItem(src.kind === "hazard" ? "hazard" : src.kind, `${src.name} copy`, 0, 0);
    copy.id = fresh.id;
    copy.name = fresh.name;
    copy.actual = { arrived: null, departed: null };
    state.apply("duplicate", (p) => {
      const idx = p.items.findIndex((x) => x.id === id);
      p.items.splice(idx + 1, 0, copy);
    });
    state.select(copy.id);
  },
  openProfile() {
    document.dispatchEvent(new CustomEvent("modcruise:profile"));
  },
};

// Move a positioned item and take its depth from the grid unless the depth was typed.
export async function moveItemTo(itemId, lat, lon) {
  const item = state.plan.items.find((x) => x.id === itemId);
  if (!item?.position) return;
  let d = null;
  if (item.depth_source !== "user" && (item.kind === "station" || item.kind === "mooring")) d = await api.depth(lat, lon);
  (ui.flashIds ??= []).push(itemId);
  state.apply("move", (p) => {
    const it = p.items.find((x) => x.id === itemId);
    it.position = { lat, lon };
    if (d) {
      it.depth = d.depth;
      it.depth_grid = d.grid;
      it.depth_source = "grid";
    }
  });
}
window.moveItemTo = moveItemTo;

// Flash a schedule row after the next render, so the re-render does not wipe it.
export function flashRow(id) {
  const tr = document.querySelector(`#schedule tr[data-id="${id}"]`);
  if (tr) {
    tr.classList.remove("flash");
    void tr.offsetWidth;
    tr.classList.add("flash");
  }
}

const versionHandlers = {
  toggleAll() {
    ui.versionsAll = !ui.versionsAll;
    renderVersions($("versions-panel"), cruise, ui, versionHandlers);
  },
  async open(version) {
    if (!confirmLeave(`Open v${version} read-only?`)) return;
    const plan = await api.getPlan(version);
    ui.viewing = version;
    state.readOnly = true;
    state.load(plan);
    banner(`Viewing v${version} read-only.`, 0, [["back to current", () => loadCurrent()]]);
  },
  async compare(version) {
    ui.compare = version;
    ui.comparePlan = version == null ? null : await api.getPlan(version);
    handle.setGhosts(ui.comparePlan);
    renderAll();
  },
  async restore(version) {
    const message = window.prompt(`Restore v${version} as a new version. Message:`, `restore v${version}`);
    if (message == null) return;
    const saved = await api.restore(version, message);
    await refreshCruise();
    ui.viewing = null;
    // edits made before opening this version are still a draft; keep them and offer them
    const hadDraft = Boolean(state.draft()?.plan);
    state.markSaved(saved, { keepDraft: hadDraft });
    if (hadDraft) offerDraft(saved);
    else banner(`Restored v${version} as v${saved.meta.version}.`, 3000);
  },
};

// ----- save, load, draft, events ----------------------------------------

async function refreshCruise() {
  const c = await api.getCruise();
  cruise.versions = c.versions;
  cruise.current_version = c.current_version;
}

async function save(force = false) {
  const message = window.prompt("Save as a new version. Message:", "");
  if (message == null) return;
  await saveWith(message, force);
}

async function saveWith(message, force) {
  try {
    const saved = await api.savePlan(state.plan, message, force);
    await refreshCruise();
    state.markSaved(saved);
    document.dispatchEvent(new CustomEvent("modcruise:saved"));
    banner(`Saved v${saved.meta.version}.`, 2500);
  } catch (e) {
    if (e.status === 409) {
      banner(`A newer version (v${e.body.current_version}) is on disk.`, 0, [
        ["reload it (your draft is offered again)", () => loadCurrent()],
        ["force save", () => saveWith(message, true)],
      ]);
    } else {
      banner(`Save failed: ${e.detail}`, 6000);
    }
  }
}

// Unsaved edits are never thrown away by a load: the draft stays in storage and is
// offered again once the current version is on screen.
function confirmLeave(question) {
  if (!state.dirty) return true;
  return window.confirm(`Your unsaved edits stay as a draft and are offered again here. ${question}`);
}

async function loadCurrent() {
  if (!confirmLeave("Load the current version?")) return false; // the banner stays up
  const plan = await api.getPlan();
  ui.viewing = null;
  state.readOnly = false;
  state.load(plan);
  hideBanner();
  offerDraft(plan);
}

// The restore-or-discard banner for a stored draft, shown at boot and after a load.
function offerDraft(plan) {
  const draft = state.draft();
  if (!draft?.plan) return;
  const newer = draft.baseVersion !== plan.meta?.version;
  const text = newer
    ? `An unsaved draft based on v${draft.baseVersion} from ${draft.savedAt.slice(0, 16).replace("T", " ")} exists; the current version is v${plan.meta?.version}.`
    : `An unsaved draft from ${draft.savedAt.slice(0, 16).replace("T", " ")} exists.`;
  banner(text, 0, [
    ["restore the draft", () => {
      state.restoreDraft();
      hideBanner();
    }],
    ["discard it", () => {
      state.clearDraft();
      state.load(plan);
    }],
  ]);
}

function banner(text, ms = 0, buttons = []) {
  const b = $("banner");
  b.replaceChildren(text);
  for (const [label, fn] of buttons) {
    const btn = document.createElement("button");
    btn.textContent = label;
    btn.addEventListener("click", async () => {
      hideBanner();
      // a handler that returns false (a canceled confirm) wants its banner back
      if ((await fn()) === false) b.hidden = false;
    });
    b.append(btn);
  }
  const close = document.createElement("button");
  close.textContent = "×";
  close.addEventListener("click", hideBanner);
  b.append(close);
  b.hidden = false;
  if (ms) setTimeout(() => (b.textContent === text || b.firstChild?.textContent === text) && hideBanner(), ms);
}
function hideBanner() {
  $("banner").hidden = true;
}
window.banner = banner;

async function boot() {
  const plan = await api.getPlan();
  state.load(plan);
  offerDraft(plan);
}

api.events({
  version({ current_version }) {
    if (current_version !== cruise.current_version) {
      refreshCruise().then(() => {
        renderVersions($("versions-panel"), cruise, ui, versionHandlers);
        if (!ui.viewing && current_version !== state.baseVersion) {
          banner(`A newer version (v${current_version}) was saved on disk.`, 0, [["load it", () => loadCurrent()]]);
        }
      });
    }
  },
  position: (ev) => live.applyPosition(ev),
  projection(ev) {
    live.applyProjection(ev);
    // a field being typed or a row being dragged must survive the periodic projection
    if (shouldDeferRender(document.activeElement, [$("item-panel"), $("schedule"), $("params-panel")])) return;
    if (document.querySelector("#schedule tr.over")) return;
    renderSchedule($("schedule"), state, ui.result, scheduleHandlers, live);
    renderItemPanel($("item-panel"), state, selectedItem(), ui.result, panelHandlers, live);
  },
  layers: (listing) => applyGridListing(listing),
});
// a shore cruise has no feed, so the waiting banner would never clear
attachLive(handle, live, { banner: shipMode ? $("live-banner") : null });
setInterval(() => live.tick(), 1000);
api
  .live()
  .then((snapshot) => {
    live.applySnapshot(snapshot);
    // the track clip now follows the server clock, not this machine's (`tracks` is
    // set up below, before this resolves)
    tracks.tick();
    renderLayerRows();
  })
  .catch((e) => showError(`live: ${e.message}`));

document.addEventListener("keydown", (ev) => {
  if ((ev.ctrlKey || ev.metaKey) && ev.key.toLowerCase() === "z") {
    const tag = document.activeElement?.tagName;
    if (tag === "INPUT" || tag === "TEXTAREA") return;
    ev.preventDefault();
    if (ev.shiftKey) state.redo();
    else state.undo();
  }
});

// ----- layer panel -------------------------------------------------------

$("contour-interval").value = manifest.contour_interval_m;
$("contour-interval").addEventListener("change", (ev) => {
  const v = Number(ev.target.value);
  if (v > 0) handle.setContourInterval(v);
});
for (const box of document.querySelectorAll("#layers input[type=checkbox]")) {
  box.addEventListener("change", () => handle.setLayerVisible(box.dataset.layer, box.checked));
}
api.colormaps().then((maps) => {
  const sel = $("colormap");
  for (const name of Object.keys(maps)) {
    const o = document.createElement("option");
    o.value = name;
    o.textContent = name;
    if (name === manifest.colormap) o.selected = true;
    sel.append(o);
  }
  if (maps[manifest.colormap]) handle.setColormap(maps[manifest.colormap]);
  sel.addEventListener("change", () => handle.setColormap(maps[sel.value]));
});

handle.on("select", ({ id, extend }) => {
  if (id) state.select(id, extend);
  else if (!extend) state.clearSelection();
});

// ----- grid and track layers ---------------------------------------------
// The same rows as the ship page, in a block folded under the layer bar. In ship mode
// the track layers are clipped to the page clock like on the ship page; in shore mode
// there is no ship clock and they are drawn whole.

const grids = createGridLayers({ handle, storage: window.localStorage });
const tracks = createTrackLayers({
  handle,
  storage: window.localStorage,
  fetchData: api.trackData,
  now: () => (shipMode ? live.now().getTime() / 1000 : null),
});
function renderLayerRows() {
  renderGridRows(document, $("grid-rows"), grids, { onChange: renderLayerRows });
  renderTrackRowsQuiet();
  const ready = [...grids.rows(), ...tracks.rows()].filter((r) => r.status === "ready").length;
  $("grid-fold").textContent = `layers (${ready})`;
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
const trackError = (e) => showError(`track layers: ${e?.message ?? e}`);
// `listing` is the /api/layers object, fetched on boot and carried by every layers event.
function applyGridListing(listing) {
  grids.apply(listing);
  // the rows show the new data's range once it is drawn, or the fetch's error
  tracks.apply(listing).then(renderLayerRows).catch(trackError);
  renderLayerRows();
  applyFeatureListing(listing).catch((e) => showError(`features layers: ${e.message}`));
}

// ----- features layers ---------------------------------------------------
// The features layers of the layers folder (a manifest.toml and a features.geojson,
// such as a cable route), drawn and synced as on the ship page, with one checkbox
// each in the layer bar after the built-in layers. The scratch drawings have their
// own checkbox and are left out here.

const featureStamps = {}; // features layer name -> manifest stamp last fetched
const featureOn = {}; // features layer name -> shown
async function applyFeatureListing(listing) {
  const layers = (listing.layers ?? []).filter((l) => l.name !== "scratch");
  for (const l of layers) if (l.kind === "features" && !(l.name in featureOn)) featureOn[l.name] = true;
  // a bad style key is drawn with the default style and named in the readout
  for (const l of layers) if (l.kind === "features" && l.error) showError(l.error);
  const names = await syncFeatureLayers(layers, featureStamps, {
    fetchLayer: api.getLayer,
    apply: (l, fc) => {
      handle.setFeatureLayer(l.name, fc, l.style ?? {});
      handle.setLayerVisible(`feat-${l.name}`, featureOn[l.name]);
    },
    onError: (l, e) => showError(`layer ${l.name}: ${e.message}`),
  });
  for (const name of Object.keys(featureOn)) {
    if (!names.has(name)) {
      handle.setFeatureLayer(name, null);
      delete featureOn[name];
      delete featureStamps[name];
    }
  }
  renderFeatureToggles(Object.fromEntries(layers.map((l) => [l.name, l.title ?? l.name])));
}
function renderFeatureToggles(titles) {
  $("feature-toggles").replaceChildren(
    ...Object.entries(featureOn).map(([name, on]) => {
      const box = document.createElement("input");
      box.type = "checkbox";
      box.checked = on;
      box.addEventListener("change", () => {
        featureOn[name] = box.checked;
        handle.setLayerVisible(`feat-${name}`, box.checked);
      });
      const label = document.createElement("label");
      label.append(box, ` ${titles[name] ?? name}`);
      return label;
    }),
  );
}
$("layer-rows").hidden = localStorage.getItem("modcruise:editor:gridfold") !== "open";
$("grid-fold").addEventListener("click", () => {
  const rows = $("layer-rows");
  rows.hidden = !rows.hidden;
  localStorage.setItem("modcruise:editor:gridfold", rows.hidden ? "closed" : "open");
});
api.layers().then(applyGridListing).catch((e) => showError(`layers: ${e.message}`));
// the track layers' clip and range follow the clock every few seconds, and a failed fetch
// is retried; only the track rows are redrawn, a grid row under the pointer is left be,
// and so is an open select in the track rows, since a redraw would close it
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

// The value readout rides on the editor's readout line through editing.js. The track
// segment under the cursor is read from the map at once; the grids take one request
// for every visible grid layer, at most five a second, and the last response wins.
let gridReadoutSeq = 0;
const updateGridReadout = throttled((ev) => {
  const trackText = tracks.readout(handle.trackFeatureAt(ev.point));
  const sel = grids.visibleSel();
  const seq = ++gridReadoutSeq;
  if (!sel) {
    window.editor?.setGridReadout?.(trackText);
    return;
  }
  const { lat, lng } = ev.lngLat;
  api
    .layerValues(lat, lng, sel)
    .then((values) => {
      if (seq === gridReadoutSeq) window.editor?.setGridReadout?.([trackText, grids.readout(values)].filter(Boolean).join(" · "));
    })
    .catch(() => {});
}, 200);
handle.on("mousemove", updateGridReadout);
handle.on("mouseout", () => updateGridReadout.cancel());

export { state, handle, ui, cruise, api, live, recompute, renderAll, banner, grids, tracks };
window.editor = { state, handle, ui, cruise, api, live, renderAll, moveItemTo, flashRow, banner, grids, tracks };

await boot();
// a module that fails to load is reported, not swallowed: the editor would otherwise
// come up with no toolbar and no message. extras.js is optional and may be absent.
const loadModule = (name) => import(name).catch((e) => {
  showError(`${name}: ${e.message}`);
  return null;
});
const editing = await loadModule("./editing.js");
if (editing?.setupEditing) editing.setupEditing(window.editor);
const tools = await loadModule("./tools.js");
if (tools?.setupTools) tools.setupTools(window.editor);
const extras = await import("./extras.js").catch(() => null);
if (extras?.setupExtras) extras.setupExtras(window.editor);
