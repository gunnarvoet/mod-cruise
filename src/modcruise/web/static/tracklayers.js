// Track layers in the browser: the per-viewer state (on or off, the chosen variable, the
// show window, and per variable the range mode, near-ship hours, fixed range, and
// colormap, remembered by layer name; the draw order, remembered as a list of names top
// first), the range math, the GeoJSON segments, and the calls on the map handle. No DOM
// in here, so the node tests can drive it.

import { formatValue } from "./gridlayers.js";

const KEY = "modcruise:tracks";
const ORDER_KEY = "modcruise:tracks:order";
const WINDOWS = ["all", "24", "6"];
const MODES = ["shown", "near", "fixed"];
const NEAR_H = 3;
const LO = 0.02;
const HI = 0.98;
const HOUR = 3600;
// how often the pages move the clip to the clock, in milliseconds
export const TRACK_TICK_MS = 5000;

// a newest drawn point older than this, in seconds, marks the row: the producer, the
// share, or the sensor stopped
export const TRACK_STALE_S = 15 * 60;

// "<1 min", "14 min", "2 h 05 min", "3 d" for an age in seconds.
export function ageText(s) {
  const min = Math.floor(s / 60);
  if (min < 1) return "<1 min";
  if (min < 60) return `${min} min`;
  if (min < 48 * 60) return `${Math.floor(min / 60)} h ${String(min % 60).padStart(2, "0")} min`;
  return `${Math.floor(min / 1440)} d`;
}

// Whether `active` is a number input inside the rows `box`, where a redraw would eat the
// typing. A checkbox or select keeps focus after a click too, but its change must redraw.
export function typingIn(box, active) {
  return Boolean(active && box.contains(active) && active.tagName === "INPUT" && active.type === "number");
}

const finite = (v) => typeof v === "number" && Number.isFinite(v);
const own = (obj, key) => obj != null && typeof key === "string" && Object.hasOwn(obj, key);

// The first index whose time is at least x, or above x when `above`; t is ascending,
// and t.length means none.
function bisect(t, x, above = false) {
  let lo = 0;
  let hi = t.length;
  while (lo < hi) {
    const mid = (lo + hi) >> 1;
    if (t[mid] < x || (above && t[mid] === x)) lo = mid + 1;
    else hi = mid;
  }
  return lo;
}

// The p-quantile of the finite values, by index floor(p * (n - 1)) into the sorted
// values; null when there are none. Nulls and NaN (fill values, pump off) are skipped.
export function percentile(values, p) {
  const s = values.filter(finite).sort((a, b) => a - b);
  if (!s.length) return null;
  return s[Math.floor(p * (s.length - 1))];
}

// One LineString per consecutive pair whose values are both present and whose time step
// is at most gapS, with the later point's time and value as `t` and `v`.
export function buildSegments(data, varName, gapS) {
  const { t, lat, lon } = data;
  const v = data.vars?.[varName] ?? [];
  const features = [];
  for (let i = 1; i < t.length; i++) {
    if (!finite(v[i]) || !finite(v[i - 1]) || t[i] - t[i - 1] > gapS) continue;
    features.push({
      type: "Feature",
      geometry: { type: "LineString", coordinates: [[lon[i - 1], lat[i - 1]], [lon[i], lat[i]]] },
      properties: { t: t[i], v: v[i] },
    });
  }
  return { type: "FeatureCollection", features };
}

// Equal ends (a constant record) widen so the color scale has a width, as on the server.
function widen(lo, hi) {
  if (hi > lo) return [lo, hi];
  const pad = Math.max(Math.abs(lo) * 1e-3, 1e-6);
  return [lo - pad, hi + pad];
}

const sameStops = (a, b) => JSON.stringify(a) === JSON.stringify(b);

export function createTrackLayers({ handle, storage = null, fetchData, now = () => null } = {}) {
  let entries = []; // track entries of the last listing, top first
  let order = loadOrder(); // layer names, top first
  const state = loadState();
  const requested = {}; // name -> stamp last asked of fetchData
  const loaded = {}; // name -> { stamp, data } fetched
  const drawn = {}; // name -> { stamp, var } currently on the map
  const loadError = {}; // name -> message of a failed fetch
  const rangeCache = {}; // name -> { key, lo, hi }: the percentiles of the last view
  // The page clock as of the last tick (or of creation). Rows, readouts, new data, and
  // changes between ticks use it too, so every drawn layer has the same clip and the
  // colorbar always matches the colors on the map.
  let clock = now();

  function loadState() {
    try {
      const raw = storage?.getItem(KEY);
      const parsed = raw ? JSON.parse(raw) : {};
      return parsed && typeof parsed === "object" && !Array.isArray(parsed) ? parsed : {};
    } catch (e) {
      return {};
    }
  }
  function saveState() {
    try {
      storage?.setItem(KEY, JSON.stringify(state));
    } catch (e) {
      // private window: the choice lasts for this page only
    }
  }
  function loadOrder() {
    try {
      const parsed = JSON.parse(storage?.getItem(ORDER_KEY) ?? "null");
      return Array.isArray(parsed) && parsed.every((n) => typeof n === "string") ? parsed : [];
    } catch (e) {
      return [];
    }
  }
  function saveOrder() {
    try {
      storage?.setItem(ORDER_KEY, JSON.stringify(order));
    } catch (e) {
      // as above
    }
  }

  const ready = (name) => entries.find((e) => e.name === name && e.status === "ready");
  const varEntry = (e, name) => (e.vars ?? []).find((v) => v.name === name);

  // The remembered state of a ready entry, repaired against the entry: a variable that
  // left the file goes back to default_var.
  function ensure(e) {
    const raw = state[e.name];
    const st = raw && typeof raw === "object" && !Array.isArray(raw) ? raw : {};
    const names = (e.vars ?? []).map((v) => v.name);
    const fallback = names.includes(e.default_var) ? e.default_var : names[0];
    state[e.name] = {
      on: st.on !== false,
      var: names.includes(st.var) ? st.var : fallback,
      window: WINDOWS.includes(st.window) ? st.window : "all",
      vars: st.vars && typeof st.vars === "object" && !Array.isArray(st.vars) ? st.vars : {},
    };
    return state[e.name];
  }

  // The listing's stops for a variable come from its sidecar colormap or viridis; the
  // name is the colormap with equal stops.
  function defaultCmap(e, v) {
    const cmaps = e.cmaps ?? {};
    const hit = Object.keys(cmaps).find((c) => sameStops(cmaps[c], v.stops));
    return hit ?? "viridis";
  }

  // The effective per-variable choices: what the viewer set, over the listing's defaults.
  // Only what the viewer set is stored, so a sidecar change reaches viewers who never
  // touched that choice.
  function varState(e, varName) {
    const v = varEntry(e, varName) ?? {};
    const raw = ensure(e).vars[varName];
    const s = raw && typeof raw === "object" ? raw : {};
    const cmaps = e.cmaps ?? {};
    const dflt = defaultCmap(e, v);
    return {
      mode: MODES.includes(s.mode) ? s.mode : v.fixed ? "fixed" : "shown",
      nearH: finite(s.nearH) && s.nearH > 0 ? s.nearH : NEAR_H,
      vmin: finite(s.vmin) && finite(s.vmax) ? s.vmin : v.fixed ? v.vmin : null,
      vmax: finite(s.vmin) && finite(s.vmax) ? s.vmax : v.fixed ? v.vmax : null,
      cmap: own(cmaps, s.cmap) ? s.cmap : own(cmaps, dflt) || !Object.keys(cmaps).length ? dflt : Object.keys(cmaps)[0],
    };
  }
  function storeVar(e, varName, fields) {
    const st = ensure(e);
    const raw = st.vars[varName];
    st.vars[varName] = { ...(raw && typeof raw === "object" ? raw : {}), ...fields };
    saveState();
  }

  // The window, clip, and color range of a layer for the clock now. tEnd is the clock
  // clipped to the last point; the drawn points are those up to tEnd and inside the
  // window; near takes the last nearH hours ending at the newest drawn point. The
  // percentiles are kept per layer, keyed by the data, the variable, and the indices of
  // the first and last picked point, so a hover or a clock tick between two samples
  // never sorts again.
  function view(e) {
    const st = ensure(e);
    const vs = varState(e, st.var);
    const v = varEntry(e, st.var) ?? {};
    const d = loaded[e.name]?.data;
    const t = d?.t ?? [];
    const t1 = finite(clock) ? clock : null;
    const last = t.length ? t[t.length - 1] : null;
    const tEnd = last == null ? t1 : Math.min(t1 ?? Infinity, last);
    const hours = st.window === "all" ? null : Number(st.window);
    const t0 = hours == null || tEnd == null ? null : tEnd - hours * HOUR;
    let lo = null;
    let hi = null;
    if (vs.mode === "fixed" && finite(vs.vmin) && finite(vs.vmax)) {
      [lo, hi] = [vs.vmin, vs.vmax];
    } else if (vs.mode !== "fixed" && d && tEnd != null) {
      const iEnd = bisect(t, tEnd, true) - 1; // the newest drawn point
      let from = t0 ?? -Infinity;
      if (vs.mode === "near" && iEnd >= 0) from = Math.max(from, t[iEnd] - vs.nearH * HOUR);
      const iStart = bisect(t, from);
      const key = `${loaded[e.name].stamp}|${st.var}|${iStart}|${iEnd}`;
      if (rangeCache[e.name]?.key !== key) {
        const picked = iEnd >= iStart ? (d.vars?.[st.var] ?? []).slice(iStart, iEnd + 1) : [];
        rangeCache[e.name] = { key, lo: percentile(picked, LO), hi: percentile(picked, HI) };
      }
      ({ lo, hi } = rangeCache[e.name]);
    }
    if (lo == null || hi == null) [lo, hi] = [v.vmin ?? 0, v.vmax ?? 1];
    const [vmin, vmax] = widen(lo, hi);
    return { st, vs, v, vmin, vmax, t0, t1, stops: e.cmaps?.[vs.cmap] ?? v.stops ?? [] };
  }

  // The track nearest above index i that is on the map, the one a (re)drawn track goes below.
  function drawnAbove(i) {
    const above = entries.slice(0, i).reverse().find((e) => e.status === "ready" && drawn[e.name]);
    return above ? above.name : null;
  }

  // The fetched data holds the layer's chosen variable.
  const holds = (e) => Array.isArray(loaded[e.name]?.data?.vars?.[ensure(e).var]);

  // Old segments of another variable (a rewrite dropped it, the refetch is on its way)
  // are left as they are, never colored with the new variable's range.
  function style(e) {
    if (drawn[e.name]?.var !== ensure(e).var) return;
    const { vmin, vmax, t0, t1, stops } = view(e);
    handle.setTrackStyle(e.name, { stops, vmin, vmax, t0, t1 });
  }

  // Put the fetched data on the map with the chosen variable's segments.
  function draw(e) {
    const got = loaded[e.name];
    if (!got) return;
    const st = ensure(e);
    const i = entries.indexOf(e);
    const fc = buildSegments(got.data, st.var, e.gap_s ?? 300);
    handle.setLayerVisible(`track-${e.name}`, st.on); // recorded before the layer exists
    handle.setTrackLayer(e.name, fc, { before: drawnAbove(i) });
    drawn[e.name] = { stamp: got.stamp, var: st.var };
    style(e);
  }

  function fetchFor(e) {
    const { name, stamp } = e;
    requested[name] = stamp;
    delete loadError[name];
    let p;
    try {
      p = Promise.resolve(fetchData(name, stamp));
    } catch (err) {
      p = Promise.reject(err);
    }
    return p.then(
        (data) => {
          // a newer stamp asked for meanwhile, or the layer left: drop this one
          if (requested[name] !== stamp) return;
          const cur = ready(name);
          if (!cur || cur.stamp !== stamp) return;
          loaded[name] = { stamp, data };
          draw(cur);
        },
        (err) => {
          if (requested[name] !== stamp) return;
          delete requested[name]; // the next tick or listing tries again
          loadError[name] = `track data not loaded: ${err?.message ?? err}`;
        },
      );
  }

  // Take a layers listing. Refetches a track only when its stamp changed; the returned
  // promise resolves once the fetches started here are drawn.
  function apply(listing) {
    const tracks = (listing.layers ?? []).filter((e) => e.kind === "track");
    const names = new Set(tracks.map((e) => e.name));
    const kept = order.filter((n) => names.has(n));
    const fresh = tracks.filter((e) => !kept.includes(e.name)).map((e) => e.name);
    const next = [...fresh.reverse(), ...kept];
    if (JSON.stringify(next) !== JSON.stringify(order)) {
      order = next;
      saveOrder();
    }
    entries = order.map((n) => tracks.find((e) => e.name === n));
    const keep = new Set();
    const pending = [];
    for (const e of entries) {
      if (e.status !== "ready") continue;
      keep.add(e.name);
      const st = ensure(e);
      // the chosen variable changed under the drawn one (a rewrite dropped it): redraw
      // from the data at hand when it holds the new one, else wait for the refetch
      if (drawn[e.name] && drawn[e.name].var !== st.var && holds(e)) draw(e);
      if (requested[e.name] !== e.stamp) pending.push(fetchFor(e));
    }
    // a failed refetch drops the name from `requested` while the old data stays drawn,
    // so every name known in any of the three is checked
    const known = new Set([...Object.keys(requested), ...Object.keys(loaded), ...Object.keys(drawn)]);
    for (const name of known) {
      if (keep.has(name)) continue;
      delete requested[name];
      delete loaded[name];
      delete loadError[name];
      if (drawn[name]) {
        delete drawn[name];
        handle.setTrackLayer(name, null);
      }
    }
    return Promise.all(pending).then(() => undefined);
  }

  function modeLabel(st, vs) {
    if (vs.mode === "fixed") return "fixed";
    if (vs.mode === "near") return `near ship ${vs.nearH} h`;
    return st.window === "all" ? "all shown" : `last ${st.window} h`;
  }

  function rows() {
    return entries.map((e, i) => {
      const base = {
        name: e.name,
        kind: "track",
        status: e.status,
        title: e.title ?? e.name,
        error: e.error ?? loadError[e.name] ?? null,
        first: i === 0,
        last: i === entries.length - 1,
      };
      if (e.status !== "ready") return { ...base, on: false };
      const { st, vs, v, vmin, vmax, stops } = view(e);
      // the age of the newest point at or before the page clock; none without a clock
      // (the shore editor) or before the data arrives
      const t = loaded[e.name]?.data?.t ?? [];
      const iLast = finite(clock) ? bisect(t, clock, true) - 1 : -1;
      const age = iLast >= 0 ? clock - t[iLast] : null;
      return {
        ...base,
        age,
        stale: age != null && age > TRACK_STALE_S,
        lastTime: iLast >= 0 ? new Date(t[iLast] * 1000).toISOString().slice(11, 16) : null,
        on: st.on,
        var: st.var,
        vars: (e.vars ?? []).map((x) => ({ name: x.name, title: x.title ?? x.name })),
        window: st.window,
        mode: vs.mode,
        nearH: vs.nearH,
        vmin,
        vmax,
        unit: v.unit ?? "",
        stops,
        cmap: vs.cmap,
        cmaps: Object.keys(e.cmaps ?? {}),
        modeLabel: modeLabel(st, vs),
      };
    });
  }

  // Restyle a drawn layer after a change; an off layer is restyled when turned on.
  function restyle(e) {
    if (drawn[e.name] && ensure(e).on) style(e);
  }

  function toggle(name) {
    const e = ready(name);
    if (!e) return;
    const st = ensure(e);
    st.on = !st.on;
    saveState();
    if (st.on && drawn[name]) style(e);
    handle.setLayerVisible(`track-${name}`, st.on);
  }

  function setVar(name, varName) {
    const e = ready(name);
    if (!e || !varEntry(e, varName)) return;
    const st = ensure(e);
    if (st.var === varName) return;
    st.var = varName;
    saveState();
    if (drawn[name] && holds(e)) draw(e);
  }

  function setWindow(name, w) {
    const e = ready(name);
    if (!e || !WINDOWS.includes(w)) return;
    ensure(e).window = w;
    saveState();
    restyle(e);
  }

  // Switching to fixed starts from the range on screen.
  function setMode(name, mode) {
    const e = ready(name);
    if (!e || !MODES.includes(mode)) return;
    const { st, vs, vmin, vmax } = view(e);
    if (vs.mode === mode) return;
    storeVar(e, st.var, mode === "fixed" ? { mode, vmin, vmax } : { mode });
    restyle(e);
  }

  function setNearHours(name, h) {
    const e = ready(name);
    const hours = Number(h);
    if (!e || !Number.isFinite(hours) || hours <= 0) return;
    storeVar(e, ensure(e).var, { nearH: hours });
    restyle(e);
  }

  function setFixed(name, vmin, vmax) {
    const e = ready(name);
    const [a, b] = [Number(vmin), Number(vmax)];
    if (!e || !Number.isFinite(a) || !Number.isFinite(b)) return;
    storeVar(e, ensure(e).var, { mode: "fixed", vmin: Math.min(a, b), vmax: Math.max(a, b) });
    restyle(e);
  }

  function setCmap(name, cmap) {
    const e = ready(name);
    if (!e || !own(e.cmaps, cmap)) return;
    storeVar(e, ensure(e).var, { cmap });
    restyle(e);
  }

  // Swap a track with its neighbor: delta -1 is up (drawn above), +1 is down.
  function move(name, delta) {
    const i = order.indexOf(name);
    const j = i + delta;
    if (i < 0 || j < 0 || j >= order.length) return;
    [order[i], order[j]] = [order[j], order[i]];
    entries = order.map((n) => entries.find((e) => e.name === n));
    saveOrder();
    if (drawn[name]) handle.moveTrackLayer(name, { before: drawnAbove(j) });
  }

  // The clock moved: take it, and re-apply the clip, the window, and the range of every
  // drawn layer. A fetch that failed is tried again; the returned promise resolves once
  // those retries settle.
  function tick() {
    clock = now();
    const retries = [];
    for (const e of entries) {
      if (e.status !== "ready") continue;
      restyle(e);
      if (loadError[e.name] && requested[e.name] !== e.stamp) retries.push(fetchFor(e));
    }
    return Promise.all(retries).then(() => undefined);
  }

  // `title variable value unit, HH:MM UTC` for a rendered segment of a track layer.
  function readout(feature) {
    const id = feature?.layer?.id ?? feature?.source ?? "";
    const e = id.startsWith("track-") ? ready(id.slice(6)) : null;
    if (!e) return "";
    // segments still of a variable the rewrite dropped are named by it, two decimals
    const { st, v: chosen, vmin, vmax } = view(e);
    const varName = drawn[e.name]?.var ?? st.var;
    const stale = varName !== st.var;
    const v = stale ? (varEntry(e, varName) ?? {}) : chosen;
    const value = feature.properties?.v;
    const t = feature.properties?.t;
    const span = stale ? null : vmax - vmin;
    const text = finite(value) ? `${formatValue(value, span)}${v.unit ? ` ${v.unit}` : ""}` : "–";
    const hhmm = finite(t) ? `, ${new Date(t * 1000).toISOString().slice(11, 16)} UTC` : "";
    return `${e.title ?? e.name} ${v.title ?? varName} ${text}${hhmm}`;
  }

  return { apply, rows, toggle, setVar, setWindow, setMode, setNearHours, setFixed, setCmap, move, tick, readout };
}

// Whether a pointer button is held on each document the rows were drawn in, and what
// waits for its release.
const pointers = new WeakMap();
function pointerOf(doc) {
  let p = pointers.get(doc);
  if (!p) {
    p = { down: false, waiting: [] };
    const up = () => {
      p.down = false;
      for (const fn of p.waiting.splice(0)) setTimeout(fn, 0);
    };
    doc.addEventListener("pointerdown", () => (p.down = true), true);
    doc.addEventListener("pointerup", up, true);
    doc.addEventListener("pointercancel", up, true);
    pointers.set(doc, p);
  }
  return p;
}

// Run fn once the focus has settled: on the next turn, or with a button held (the blur
// came from a press), after its release, so a redraw never takes the button the click
// is about to land on. The click fires in the same turn as the release.
function afterFocusSettles(doc, fn) {
  const p = pointerOf(doc);
  if (p.down) p.waiting.push(fn);
  else setTimeout(fn, 0);
}

// The track rows of the Layers block, shared by the ship page and the editor, in the
// grid rows' markup family. `doc` is the document, passed in so this module never
// touches the DOM at import time. `onChange` runs after every change, and after a
// number input loses focus, so the caller can redraw the rows it skipped while the
// viewer was typing.
export function renderTrackRows(doc, container, tracks, { onChange = () => {} } = {}) {
  pointerOf(doc);
  const el = (tag, cls, text) => {
    const n = doc.createElement(tag);
    if (cls) n.className = cls;
    if (text != null) n.textContent = text;
    return n;
  };
  const act = (fn) => () => {
    fn();
    onChange();
  };
  const line = (label, ...children) => {
    const div = el("div", "trk-line");
    div.append(el("span", "trk-lbl", label), ...children);
    return div;
  };
  const select = (options, value, title, fn) => {
    const s = el("select");
    s.title = title;
    for (const [v, text] of options) {
      const o = el("option", null, text);
      o.value = v;
      o.selected = v === value;
      s.append(o);
    }
    s.addEventListener("change", act(() => fn(s.value)));
    return s;
  };
  const seg = (options, value, fn) => {
    const div = el("div", "trk-seg");
    for (const [v, text] of options) {
      const b = el("button", v === value ? "on" : null, text);
      b.addEventListener("click", act(() => fn(v)));
      div.append(b);
    }
    return div;
  };
  // A number input commits on Enter or when it loses focus, and the caller refreshes
  // the colorbar labels in place: a redraw of the row would take the focus, and on a
  // blur caused by a click it would swallow that click. Once the focus has left, the
  // caller redraws the rows, whose labels a clock tick may have moved meanwhile.
  // `edited` is set once the viewer types in it.
  const number = (value, title, step, commit) => {
    const n = el("input");
    n.type = "number";
    n.step = step;
    n.title = title;
    n.value = value;
    n.edited = false;
    n.addEventListener("input", () => (n.edited = true));
    n.addEventListener("change", commit);
    n.addEventListener("keydown", (ev) => {
      if (ev.key === "Enter") commit();
    });
    n.addEventListener("blur", () => afterFocusSettles(doc, onChange));
    return n;
  };
  const fillTicks = (ticks, r) => {
    const fmt = (v) => formatValue(v, r.vmax - r.vmin);
    const mid = el("span", null, r.unit ? `${r.unit} ` : "");
    mid.append(el("span", "trk-mode", r.modeLabel));
    ticks.replaceChildren(el("span", null, fmt(r.vmin)), mid, el("span", null, fmt(r.vmax)));
  };
  const nodes = [];
  for (const r of tracks.rows()) {
    const row = el("div", "grid-row trk-row");
    row.dataset.name = r.name;
    const left = el("div", "grid-box");
    if (r.status === "ready") {
      const box = el("input");
      box.type = "checkbox";
      box.checked = r.on;
      box.addEventListener("change", act(() => tracks.toggle(r.name)));
      left.append(box);
    }
    const body = el("div", "grid-body");
    body.append(el("div", r.status === "ready" ? "grid-title" : "grid-title grid-dim", r.title));
    if (r.status === "ready" && r.age != null) {
      const cls = r.stale ? "grid-dim track-age stale" : "grid-dim track-age";
      body.append(el("div", cls, `last point ${r.lastTime} UTC, ${ageText(r.age)} ago`));
    }
    if (r.status === "preparing") body.append(el("div", "grid-dim", "preparing"));
    if (r.status === "error" || (r.status === "ready" && r.error)) body.append(el("div", "grid-dim grid-error", r.error ?? "error"));
    if (r.status === "ready" && r.on) {
      const span = r.vmax - r.vmin;
      const fmt = (v) => formatValue(v, span);
      const ticks = el("div", "ticks");
      const current = () => tracks.rows().find((x) => x.name === r.name);
      body.append(
        line("variable", select(r.vars.map((v) => [v.name, v.title]), r.var, "variable", (v) => tracks.setVar(r.name, v))),
        line("show", seg([["all", "all"], ["24", "24 h"], ["6", "6 h"]], r.window, (w) => tracks.setWindow(r.name, w))),
        line("range", seg([["shown", "shown"], ["near", "near ship"], ["fixed", "fixed"]], r.mode, (m) => tracks.setMode(r.name, m))),
      );
      if (r.mode === "near") {
        const h = number(r.nearH, "hours before the newest drawn point", "0.5", () => {
          tracks.setNearHours(r.name, h.value);
          const cur = current();
          h.value = cur.nearH;
          fillTicks(ticks, cur);
        });
        h.min = "0.5";
        body.append(line("last", h, el("span", null, "h")));
      }
      if (r.mode === "fixed") {
        const step = span > 0 ? String(10 ** Math.floor(Math.log10(span) - 1)) : "any";
        // a bound the viewer did not type keeps its stored value, not the shown rounding
        const set = () => {
          const cur = current();
          tracks.setFixed(r.name, lo.edited ? lo.value : cur.vmin, hi.edited ? hi.value : cur.vmax);
          fillTicks(ticks, current());
        };
        const lo = number(fmt(r.vmin), "minimum", step, set);
        const hi = number(fmt(r.vmax), "maximum", step, set);
        body.append(line("min / max", lo, hi));
      }
      body.append(line("colormap", select(r.cmaps.map((c) => [c, c]), r.cmap, "colormap", (c) => tracks.setCmap(r.name, c))));
      const bar = el("div", "cbar");
      bar.style.background = `linear-gradient(90deg, ${r.stops.map(([f, c]) => `${c} ${Math.round(f * 100)}%`).join(", ")})`;
      body.append(bar);
      fillTicks(ticks, r);
      body.append(ticks);
    }
    const moves = el("div", "grid-move");
    for (const [delta, glyph, title] of [[-1, "▲", "move up, drawn above"], [1, "▼", "move down, drawn below"]]) {
      const b = el("button", null, glyph);
      b.title = title;
      b.disabled = delta < 0 ? r.first : r.last;
      b.addEventListener("click", act(() => tracks.move(r.name, delta)));
      moves.append(b);
    }
    row.append(left, body, moves);
    nodes.push(row);
  }
  container.replaceChildren(...nodes);
}
