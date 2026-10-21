// Grid layers in the browser: the per-viewer state (visibility and the chosen index
// per extra dimension, remembered by layer name, and the draw order, remembered as a
// list of names top first), the rows both pages draw, and the calls on the map handle. No DOM in here, so the node tests can drive it; the row
// markup lives in renderGridRows below and takes the document as a parameter.

const KEY = "modcruise:grids";
const ORDER_KEY = "modcruise:grids:order";

export function createGridLayers({ handle, storage = null } = {}) {
  let entries = []; // grid entries of the last listing, top first
  let order = loadOrder(); // layer names, top first
  let folderState = { ok: true, last_scan: null };
  const drawn = {}; // name -> stamp currently on the map
  const state = loadState();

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
  // The grid nearest above index i that is on the map, the one a (re)drawn grid goes below.
  function drawnAbove(i) {
    const above = entries.slice(0, i).reverse().find((g) => g.status === "ready" && drawn[g.name]);
    return above ? above.name : null;
  }

  const defaults = (entry) => (entry.dims ?? []).map((d) => d.default);
  function validSel(entry, sel) {
    const dims = entry.dims ?? [];
    if (!Array.isArray(sel) || sel.length !== dims.length) return null;
    for (let i = 0; i < dims.length; i++) {
      const v = sel[i];
      if (!Number.isInteger(v) || v < 0 || v >= dims[i].labels.length) return null;
    }
    return sel;
  }
  // The remembered state of a ready entry, repaired against the entry's dimensions.
  function ensure(entry) {
    const st = state[entry.name] ?? { on: true, sel: defaults(entry) };
    const sel = validSel(entry, st.sel) ?? defaults(entry);
    state[entry.name] = { on: st.on !== false, sel };
    return state[entry.name];
  }
  const ready = (name) => entries.find((e) => e.name === name && e.status === "ready");
  function selText(name) {
    const st = state[name];
    return st && st.sel.length ? st.sel.join("-") : "0";
  }

  function apply(listing) {
    const grids = (listing.layers ?? []).filter((e) => e.kind === "grid");
    folderState = listing.folder ?? { ok: true, last_scan: null };
    // the remembered order, without names that left the folder; a new grid goes on top,
    // so with nothing remembered the last listed is on top, as the server lists them
    const names = new Set(grids.map((e) => e.name));
    const kept = order.filter((n) => names.has(n));
    const fresh = grids.filter((e) => !kept.includes(e.name)).map((e) => e.name);
    const next = [...fresh.reverse(), ...kept];
    if (JSON.stringify(next) !== JSON.stringify(order)) {
      order = next;
      saveOrder();
    }
    entries = order.map((n) => grids.find((e) => e.name === n));
    const keep = new Set();
    // bottom first, so each grid is placed below the one above it that is already drawn
    for (let i = entries.length - 1; i >= 0; i--) {
      const e = entries[i];
      if (e.status !== "ready") continue;
      keep.add(e.name);
      const st = ensure(e);
      if (drawn[e.name] === e.stamp) continue;
      drawn[e.name] = e.stamp;
      handle.setLayerVisible(`grid-${e.name}`, st.on); // recorded before the layer exists
      handle.setGridLayer(e.name, e, { before: drawnAbove(i) });
      handle.setGridSelection(e.name, selText(e.name));
    }
    for (const name of Object.keys(drawn)) {
      if (!keep.has(name)) {
        delete drawn[name];
        handle.setGridLayer(name, null);
      }
    }
  }

  function rows() {
    return entries.map((e, i) => {
      const st = e.status === "ready" ? ensure(e) : null;
      return {
        name: e.name,
        status: e.status,
        first: i === 0,
        last: i === entries.length - 1,
        title: e.title ?? e.name,
        error: e.error ?? null,
        on: st ? st.on : false,
        stops: e.stops ?? [],
        vmin: e.vmin,
        vmax: e.vmax,
        unit: e.unit ?? "",
        dims: st
          ? (e.dims ?? []).map((d, i) => ({ name: d.name, label: d.labels[st.sel[i]], k: st.sel[i] + 1, n: d.labels.length }))
          : [],
      };
    });
  }

  function toggle(name) {
    const e = ready(name);
    if (!e) return;
    const st = ensure(e);
    st.on = !st.on;
    saveState();
    if (st.on) handle.setGridSelection(name, selText(name));
    handle.setLayerVisible(`grid-${name}`, st.on);
  }

  function step(name, dimIndex, delta) {
    const e = ready(name);
    if (!e || !e.dims?.[dimIndex]) return;
    const st = ensure(e);
    const n = e.dims[dimIndex].labels.length;
    st.sel[dimIndex] = (((st.sel[dimIndex] + delta) % n) + n) % n;
    saveState();
    if (st.on) handle.setGridSelection(name, selText(name));
  }

  // Swap a grid with its neighbor: delta -1 is up (drawn above), +1 is down.
  function move(name, delta) {
    const i = order.indexOf(name);
    const j = i + delta;
    if (i < 0 || j < 0 || j >= order.length) return;
    [order[i], order[j]] = [order[j], order[i]];
    entries = order.map((n) => entries.find((e) => e.name === n));
    saveOrder();
    if (drawn[name]) handle.moveGridLayer(name, { before: drawnAbove(j) });
  }

  function visibleSel() {
    return entries
      .filter((e) => e.status === "ready" && ensure(e).on)
      .map((e) => `${e.name}:${selText(e.name)}`)
      .join(",");
  }

  // Decimals from the layer's range: a 6 degree SST span reads to 0.01, a 0.5 m SSH span
  // to 0.001. Without a span, two decimals. Trailing zeros are dropped.
  function formatValue(v, span = null) {
    let digits = 2;
    if (span != null && Number.isFinite(span) && span > 0) {
      digits = span >= 100 ? 0 : span >= 10 ? 1 : span >= 1 ? 2 : Math.min(6, Math.ceil(-Math.log10(span)) + 2);
    }
    return String(Number(Number(v).toFixed(digits)));
  }

  function readout(values) {
    return entries
      .filter((e) => e.status === "ready" && ensure(e).on)
      .map((e) => {
        const v = values?.[e.name];
        const text = v == null ? "–" : `${formatValue(v, e.vmax - e.vmin)}${e.unit ? ` ${e.unit}` : ""}`;
        return `${e.title ?? e.name} ${text}`;
      })
      .join(" · ");
  }

  return { apply, rows, toggle, step, move, selText, visibleSel, readout, formatValue, folder: () => folderState };
}

// Call `fn` at most once per `ms`, leading and trailing, with the latest arguments; the
// trailing call keeps the readout right where the mouse stopped. `cancel()` drops a
// pending trailing call. `now` and `schedule` are injectable for the tests.
export function throttled(fn, ms, { now = Date.now, schedule = setTimeout, clear = clearTimeout } = {}) {
  let last = -Infinity;
  let pending = null;
  let timer = null;
  const fire = () => {
    timer = null;
    if (!pending) return;
    const args = pending;
    pending = null;
    last = now();
    fn(...args);
  };
  const wrapped = (...args) => {
    const elapsed = now() - last;
    if (elapsed >= ms) {
      last = now();
      fn(...args);
      return;
    }
    pending = args;
    if (timer == null) timer = schedule(fire, ms - elapsed);
  };
  wrapped.cancel = () => {
    pending = null;
    if (timer != null) clear(timer);
    timer = null;
  };
  return wrapped;
}

// The rows of the Layers block, shared by the ship page and the editor. `doc` is the
// document, passed in so this module never touches the DOM at import time.
export function renderGridRows(doc, container, grids, { onChange = () => {} } = {}) {
  const el = (tag, cls, text) => {
    const n = doc.createElement(tag);
    if (cls) n.className = cls;
    if (text != null) n.textContent = text;
    return n;
  };
  const nodes = [];
  const folder = grids.folder();
  if (folder && folder.ok === false) {
    const since = folder.last_scan ? ` since ${folder.last_scan.slice(11, 16)} UTC` : "";
    nodes.push(el("div", "grid-dim", `layers folder unreachable${since}`));
  }
  for (const r of grids.rows()) {
    const row = el("div", "grid-row");
    const left = el("div", "grid-box");
    if (r.status === "ready") {
      const box = el("input");
      box.type = "checkbox";
      box.checked = r.on;
      box.addEventListener("change", () => {
        grids.toggle(r.name);
        onChange();
      });
      left.append(box);
    }
    const body = el("div", "grid-body");
    body.append(el("div", r.status === "ready" ? "grid-title" : "grid-title grid-dim", r.title));
    if (r.status === "preparing") body.append(el("div", "grid-dim", "preparing"));
    if (r.status === "error") body.append(el("div", "grid-dim grid-error", r.error ?? "error"));
    if (r.status === "ready" && r.on) {
      const bar = el("div", "cbar");
      bar.style.background = `linear-gradient(90deg, ${r.stops.map(([f, c]) => `${c} ${Math.round(f * 100)}%`).join(", ")})`;
      body.append(bar);
      const ticks = el("div", "ticks");
      const span = r.vmax - r.vmin;
      ticks.append(el("span", null, grids.formatValue(r.vmin, span)), el("span", null, r.unit), el("span", null, grids.formatValue(r.vmax, span)));
      body.append(ticks);
      r.dims.forEach((d, i) => {
        const stepRow = el("div", "step");
        const prev = el("button", null, "‹");
        prev.title = `previous ${d.name}`;
        prev.addEventListener("click", () => {
          grids.step(r.name, i, -1);
          onChange();
        });
        const next = el("button", null, "›");
        next.title = `next ${d.name}`;
        next.addEventListener("click", () => {
          grids.step(r.name, i, 1);
          onChange();
        });
        stepRow.append(prev, el("span", "t", d.label), next, el("span", "n", `${d.k} of ${d.n}`));
        body.append(stepRow);
      });
    }
    const moves = el("div", "grid-move");
    for (const [delta, glyph, title] of [[-1, "▲", "move up, drawn above"], [1, "▼", "move down, drawn below"]]) {
      const b = el("button", null, glyph);
      b.title = title;
      b.disabled = delta < 0 ? r.first : r.last;
      b.addEventListener("click", () => {
        grids.move(r.name, delta);
        onChange();
      });
      moves.append(b);
    }
    row.append(left, body, moves);
    nodes.push(row);
  }
  container.replaceChildren(...nodes);
}
