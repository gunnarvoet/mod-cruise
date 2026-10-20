// Resizable side columns: the width of each column, remembered per viewer in the
// browser, and the drag handle on the column's edge. No DOM at import time, so the
// node tests can drive it; the pages create the handle elements and apply the width
// as a CSS variable on their grid.

const KEY = "modcruise:columns";

export function createColumns({ storage = null, key = KEY, defaults = {}, min = 200, max = 800 } = {}) {
  const clamp = (px) => Math.min(max, Math.max(min, Math.round(px)));
  const valid = (v) => typeof v === "number" && Number.isFinite(v) && v >= min && v <= max;
  const state = load();

  function load() {
    try {
      const parsed = JSON.parse(storage?.getItem(key) ?? "null");
      if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) return {};
      return Object.fromEntries(Object.entries(parsed).filter(([, v]) => valid(v)));
    } catch (e) {
      return {};
    }
  }
  function save() {
    try {
      storage?.setItem(key, JSON.stringify(state));
    } catch (e) {
      // private window: the width lasts for this page only
    }
  }

  const width = (name) => state[name] ?? defaults[name];
  function set(name, px) {
    state[name] = clamp(px);
    save();
    return state[name];
  }
  const widths = () => Object.fromEntries(Object.keys(defaults).map((n) => [n, width(n)]));
  return { width, set, widths };
}

// Drag `handle` to resize column `name`. `side` is where the column sits: a left
// column grows as the pointer moves right, a right column as it moves left. `apply`
// is called with the name and the new width on every move.
export function attachHandle(handle, { columns, name, side, apply }) {
  let drag = null; // { x0, w0 }
  handle.addEventListener("pointerdown", (ev) => {
    drag = { x0: ev.clientX, w0: columns.width(name) };
    handle.setPointerCapture(ev.pointerId);
    ev.preventDefault();
  });
  handle.addEventListener("pointermove", (ev) => {
    if (!drag) return;
    const delta = ev.clientX - drag.x0;
    apply(name, columns.set(name, side === "left" ? drag.w0 + delta : drag.w0 - delta));
  });
  const stop = (ev) => {
    if (!drag) return;
    drag = null;
    handle.releasePointerCapture(ev.pointerId);
  };
  handle.addEventListener("pointerup", stop);
  handle.addEventListener("pointercancel", stop);
}

// The page side: one handle element per column inside the map element, the width as a
// CSS variable `--col-<name>` on the grid, and a map resize so the canvas follows.
export function installColumns({ doc, grid, mapEl, map, storage, specs, min, max }) {
  const defaults = Object.fromEntries(specs.map((s) => [s.name, s.width]));
  const columns = createColumns({ storage, defaults, min, max });
  const apply = (name, px) => {
    grid.style.setProperty(`--col-${name}`, `${px}px`);
    map?.resize();
  };
  for (const { name, side } of specs) {
    apply(name, columns.width(name));
    const handle = doc.createElement("div");
    handle.className = `col-handle ${side}`;
    handle.title = "drag to resize the column";
    mapEl.append(handle);
    attachHandle(handle, { columns, name, side, apply });
  }
  return columns;
}
