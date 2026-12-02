// The right column: the selected item's fields, the cruise parameters behind a
// lock, the version list, and the save, export, and print actions.

import { bearingDeg, distanceNm, formatLat, formatLon, parseCoord } from "./geo.js";
import { diffPlans } from "./diff.js";
import { fmtTime, itemPositions, newItem, removeItems } from "./items.js";
import { el } from "./dom.js";
import { visibleVersions } from "./versions.js";

const row = (label, ...controls) => el("tr", {}, el("td", { class: "lbl" }, label), el("td", {}, ...controls));

// A coordinate field: parses on every keystroke, echoes the other format below,
// turns red on failure, and applies only a parsed value on change.
export function coordField(value, isLat, onApply) {
  const wrap = el("div", { class: "coord" });
  const fmt = isLat ? formatLat : formatLon;
  const input = el("input", { value: value == null ? "" : fmt(value, "dm"), size: "14" });
  const echo = el("div", { class: "echo" }, value == null ? "" : fmt(value, "decimal"));
  input.addEventListener("input", () => {
    try {
      const v = parseCoord(input.value);
      const shown = /[NSEW]|°/i.test(input.value) || input.value.trim().split(/\s+/).length > 1 ? "decimal" : "dm";
      echo.textContent = fmt(v, shown);
      input.classList.remove("bad");
    } catch (e) {
      echo.textContent = "not a coordinate";
      input.classList.add("bad");
    }
  });
  let applied = input.value;
  const apply = () => {
    if (input.value === applied) return;
    try {
      const v = parseCoord(input.value);
      applied = input.value;
      onApply(v);
    } catch (e) {
      /* a red field is never applied */
    }
  };
  input.addEventListener("change", apply);
  input.addEventListener("blur", apply);
  input.addEventListener("keydown", (ev) => {
    if (ev.key === "Enter") {
      ev.preventDefault();
      apply();
    }
  });
  wrap.append(input, echo);
  return wrap;
}

function numberField(value, step, onApply, attrs = {}) {
  const input = el("input", { type: "number", step: String(step), value: value == null ? "" : String(value), ...attrs });
  input.addEventListener("change", () => onApply(input.value === "" ? null : Number(input.value)));
  return input;
}

function textField(value, onApply, attrs = {}) {
  const input = el("input", { value: value ?? "", ...attrs });
  input.addEventListener("change", () => onApply(input.value));
  return input;
}

function selectField(value, options, onApply) {
  const s = el("select", {});
  for (const o of options) s.append(el("option", { value: o, selected: o === value ? "" : null }, o));
  s.addEventListener("change", () => onApply(s.value));
  return s;
}

function checkbox(value, onApply) {
  const c = el("input", { type: "checkbox" });
  c.checked = Boolean(value);
  c.addEventListener("change", () => onApply(c.checked));
  return c;
}

// "2027-03-01T08:00" for a datetime-local input from an ISO UTC string, and back.
const toLocalInput = (iso) => (iso ? iso.slice(0, 16) : "");
const fromLocalInput = (v) => (v ? `${v}:00Z` : null);

function datetimeField(value, onApply) {
  const input = el("input", { type: "datetime-local", value: toLocalInput(value), step: "60" });
  input.addEventListener("change", () => onApply(fromLocalInput(input.value)));
  return input;
}

// handlers: {refetchDepth(item) -> Promise, placeAt(itemId, refId, distance, bearing), openProfile(), duplicate(id),
//            moveTo(id, lat, lon), now() -> ISO string from the server clock}
// live: the live state (record, projection) or null on shore
export function renderItemPanel(container, state, item, result, handlers, live = null) {
  if (!item) {
    container.replaceChildren(el("h4", {}, "Item"), el("div", { class: "hint" }, "click an item on the map or in the schedule"));
    return;
  }
  const plan = state.plan;
  const edit = (label, mutate) =>
    state.apply(label, (p) => {
      const it = p.items.find((x) => x.id === item.id);
      if (it) mutate(it, p);
    });
  const frag = document.createDocumentFragment();
  frag.append(el("h4", {}, `Selected: ${item.name} (${item.kind})`));
  const t = el("table", { class: "fields" });

  t.append(row("name", textField(item.name, (v) => edit("rename", (it) => (it.name = v)))));

  const posRow = (label, getPos, setPos) => {
    const pos = getPos(item);
    t.append(
      row(`${label} lat`, coordField(pos?.lat, true, (v) => edit("move", (it) => (setPos(it).lat = v)))),
      row(`${label} lon`, coordField(pos?.lon, false, (v) => edit("move", (it) => (setPos(it).lon = v)))),
    );
  };

  if (item.position) {
    // a position edit goes through moveTo so stations and moorings get the grid depth
    const pos = item.position;
    const rec = live?.record;
    const shipBtn = el("button", { class: "mini", title: rec ? "place at the ship position" : "no ship position", onclick: () => handlers.moveTo(item.id, rec.lat, rec.lon) }, "ship");
    if (!rec) shipBtn.disabled = true;
    t.append(
      row("lat", coordField(pos.lat, true, (v) => handlers.moveTo(item.id, v, pos.lon)), " ", shipBtn),
      row("lon", coordField(pos.lon, false, (v) => handlers.moveTo(item.id, pos.lat, v))),
    );
  }
  if (item.kind === "tow") {
    posRow("start", (it) => it.start, (it) => it.start);
    posRow("end", (it) => it.end, (it) => it.end);
    const len = distanceNm(item.start.lat, item.start.lon, item.end.lat, item.end.lon);
    t.append(row("length", el("span", {}, `${len.toFixed(1)} nm, ${bearingDeg(item.start.lat, item.start.lon, item.end.lat, item.end.lon).toFixed(0)}°`)));
    t.append(row("tow speed", numberField(item.tow_speed_kn, 0.1, (v) => edit("tow speed", (it) => (it.tow_speed_kn = v)), { placeholder: String(plan.params?.tow?.speed_kn ?? "") }), " kn"));
    // unchecked: a line with nothing in the water, no deploy or recover time
    t.append(row("gear towed", checkbox(item.towed !== false, (v) => edit("towed", (it) => (it.towed = v)))));
  }
  if (item.kind === "hazard") {
    item.points.forEach((p, k) => {
      t.append(
        row(`pt ${k + 1} lat`, coordField(p.lat, true, (v) => edit("move", (it) => (it.points[k].lat = v)))),
        row(`pt ${k + 1} lon`, coordField(p.lon, false, (v) => edit("move", (it) => (it.points[k].lon = v)))),
      );
    });
    t.append(
      row("standoff", numberField(item.standoff_nm, 0.01, (v) => edit("standoff", (it) => (it.standoff_nm = v)), { placeholder: String(plan.params?.hazard?.standoff_nm ?? "") }), " nm"),
      row("mode", selectField(item.zone_mode ?? "default", ["default", "soft", "hard"], (v) => edit("zone mode", (it) => (it.zone_mode = v === "default" ? null : v)))),
    );
  }
  if (item.kind === "port") {
    // shown on the first port only to clear a value it no longer uses
    if (plan.items[0]?.id !== item.id || item.arrive) {
      t.append(row("fixed arrive (UTC)", datetimeField(item.arrive, (v) => edit("arrive", (it) => (it.arrive = v)))));
    }
    t.append(row("depart (UTC)", datetimeField(item.depart, (v) => edit("depart", (it) => (it.depart = v)))));
  }
  if (item.kind === "waypoint") {
    const pin = row("pinned", checkbox(item.pinned, (v) => edit("pinned", (it) => (it.pinned = v))));
    pin.title = "time this waypoint backward from the fixed port arrival after it";
    t.append(pin);
  }
  if (item.kind === "station" || item.kind === "mooring") {
    const depthInput = numberField(item.depth, 1, (v) => edit("depth", (it) => {
      it.depth = v;
      it.depth_source = v == null ? "grid" : "user";
      if (v == null) it.depth_grid = null;
    }));
    const source = item.depth_source === "user" ? "typed" : item.depth_grid ? `grid ${item.depth_grid}` : "no grid";
    const clear = el("button", { class: "mini", title: "take the depth from the grid again", onclick: () => handlers.refetchDepth(item) }, "grid");
    t.append(row("depth", depthInput, " m ", el("span", { class: "hint" }, source), " ", clear));
  }
  if (item.kind === "station") {
    const blocks = el("div", { class: "blocks" });
    item.work.forEach((w, k) => {
      const b = el("div", { class: "block" });
      b.append(
        selectField(w.kind, ["ctd", "micro", "custom"], (v) => edit("work kind", (it) => (it.work[k].kind = v))),
      );
      if (w.kind === "ctd") {
        b.append(" cast ", numberField(w.cast_depth, 1, (v) => edit("cast depth", (it) => (it.work[k].cast_depth = v)), { placeholder: "full", size: "6" }), " m, bottles ", numberField(w.bottles, 1, (v) => edit("bottles", (it) => (it.work[k].bottles = v)), { placeholder: String(plan.params?.ctd?.bottles ?? ""), size: "4" }));
      } else if (w.kind === "micro") {
        b.append(" profiles ", numberField(w.profiles, 1, (v) => edit("profiles", (it) => (it.work[k].profiles = v)), { placeholder: String(plan.params?.micro?.profiles ?? ""), size: "4" }));
      } else {
        b.append(" ", numberField(w.hours, 0.1, (v) => edit("hours", (it) => (it.work[k].hours = v)), { size: "5" }), " h ", textField(w.label, (v) => edit("label", (it) => (it.work[k].label = v)), { placeholder: "label", size: "10" }));
      }
      b.append(el("button", { class: "mini", onclick: () => edit("remove work", (it) => it.work.splice(k, 1)) }, "×"));
      blocks.append(b);
    });
    blocks.append(el("button", { class: "mini", onclick: () => edit("add work", (it) => it.work.push({ kind: "ctd", cast_depth: null, bottles: null, profiles: null, hours: null, label: "" })) }, "+ work block"));
    t.append(row("work", blocks));
  }
  if (item.kind === "mooring") {
    t.append(
      row("action", selectField(item.action, ["deploy", "recover"], (v) => edit("action", (it) => (it.action = v)))),
      row("mooring id", textField(item.mooring_id, (v) => edit("mooring id", (it) => (it.mooring_id = v)))),
      row("watch radius", numberField(item.watch_radius_nm, 0.1, (v) => edit("watch radius", (it) => (it.watch_radius_nm = v)), { placeholder: String(plan.params?.mooring?.watch_radius_nm ?? "") }), " nm"),
      row("mode", selectField(item.zone_mode ?? "default", ["default", "soft", "hard"], (v) => edit("zone mode", (it) => (it.zone_mode = v === "default" ? null : v)))),
    );
  }
  if (item.kind === "weather") {
    t.append(row("hours", numberField(item.hours, 0.5, (v) => edit("hours", (it) => (it.hours = v ?? 0)))));
  }
  if (["station", "mooring", "tow", "weather"].includes(item.kind)) {
    // a time window: start holds the work until then, end fixes the departure and the
    // item's length becomes the time left
    const start = row("start at (UTC)", datetimeField(item.start_time, (v) => edit("start time", (it) => (it.start_time = v))));
    start.title = "not before this time: the ship waits at the item before";
    const end = row("end at (UTC)", datetimeField(item.end_time, (v) => edit("end time", (it) => (it.end_time = v))));
    end.title = "depart at this time; the length is whatever time is left";
    t.append(start, end);
  }
  if (item.kind !== "hazard") {
    t.append(
      row("priority", selectField(item.priority, ["essential", "optional"], (v) => edit("priority", (it) => (it.priority = v)))),
      row("daylight only", checkbox(item.daylight_only, (v) => edit("daylight", (it) => (it.daylight_only = v)))),
      row("extra", numberField(item.extra_hours, 0.1, (v) => edit("extra", (it) => (it.extra_hours = v ?? 0))), " h"),
    );
  }
  t.append(row("note", textField(item.note, (v) => edit("note", (it) => (it.note = v)), { size: "22" })));

  // distance and bearing from the previous positioned item, and place-at
  if (itemPositions(item).length && item.kind !== "hazard") {
    const idx = plan.items.findIndex((x) => x.id === item.id);
    let prev = null;
    for (let k = idx - 1; k >= 0; k--) {
      const q = itemPositions(plan.items[k]);
      if (q.length && plan.items[k].kind !== "hazard") {
        prev = { item: plan.items[k], pos: q[q.length - 1] };
        break;
      }
    }
    const here = itemPositions(item)[0];
    if (prev) {
      const d = distanceNm(prev.pos[0], prev.pos[1], here[0], here[1]);
      const b = bearingDeg(prev.pos[0], prev.pos[1], here[0], here[1]);
      t.append(row("from previous", el("span", {}, `${d.toFixed(1)} nm at ${b.toFixed(0)}° from ${prev.item.name}`)));
    }
    const refs = plan.items.filter((x) => x.id !== item.id && itemPositions(x).length && x.kind !== "hazard");
    if (refs.length && handlers.placeAt) {
      const ref = selectField(prev?.item.id ?? refs[0].id, refs.map((x) => x.id), () => {});
      for (const o of ref.options) o.textContent = refs.find((x) => x.id === o.value).name;
      const dist = el("input", { type: "number", step: "0.1", size: "5", placeholder: "nm" });
      const brg = el("input", { type: "number", step: "1", size: "4", placeholder: "°" });
      const go = el("button", { class: "mini", onclick: () => {
        if (dist.value === "" || brg.value === "") return;
        handlers.placeAt(item.id, ref.value, Number(dist.value), Number(brg.value));
      } }, "place");
      t.append(row("place at", ref, " ", dist, " nm ", brg, "° ", go));
    }
  }

  // actual times, for the editor at sea: "now" from the server clock, and one-click fills
  // of the times the live projection inferred from the position log
  if (item.kind !== "hazard") {
    const now = handlers.now ?? (() => new Date().toISOString().slice(0, 19) + "Z");
    const inf = live?.projection?.inferred?.[item.id] ?? null;
    const fill = (field, value) =>
      value && !item.actual?.[field]
        ? el("button", { class: "mini inferred", title: `${field} ${value} inferred from the position log`, onclick: () => edit(`${field} inferred`, (it) => (it.actual[field] = value)) }, `use ${value.slice(11, 16)} (inferred)`)
        : null;
    t.append(
      row("arrived (UTC)", datetimeField(item.actual?.arrived, (v) => edit("arrived", (it) => (it.actual.arrived = v))), " ", el("button", { class: "mini", onclick: () => edit("arrived now", (it) => (it.actual.arrived = now())) }, "now"), " ", fill("arrived", inf?.arrived)),
      row("departed (UTC)", datetimeField(item.actual?.departed, (v) => edit("departed", (it) => (it.actual.departed = v))), " ", el("button", { class: "mini", onclick: () => edit("departed now", (it) => (it.actual.departed = now())) }, "now"), " ", fill("departed", inf?.departed)),
    );
  }
  frag.append(t);

  const r = (result?.rows ?? []).find((x) => x.item_id === item.id);
  if (r?.warnings?.length) frag.append(el("div", { class: "warn-text" }, r.warnings.join("; ")));
  const vs = (result?.violations ?? []).filter((v) => v.item_id === item.id);
  for (const v of vs) frag.append(el("div", { class: v.mode === "hard" ? "bad" : "warn-text" }, `${v.mode}: ${v.what} inside ${v.zone_name} (${v.distance_nm.toFixed(2)} nm)`));

  const actions = el("div", { class: "tools" });
  actions.append(
    el("button", { class: "tool", onclick: () => handlers.duplicate(item.id) }, "duplicate"),
    el("button", { class: "tool", onclick: () => {
      state.apply("delete", (p) => removeItems(p, [item.id]));
      state.clearSelection();
    } }, "delete"),
  );
  if (item.kind === "tow" && handlers.openProfile) actions.append(el("button", { class: "tool", onclick: () => handlers.openProfile() }, "depth profile"));
  frag.append(actions);
  container.replaceChildren(frag);
}

const PARAM_LABELS = {
  transit_speed_kn: ["transit speed", "kn"],
  settle_min: ["settle time", "min"],
};

// The cruise parameters, locked by default. Edits recompute at once and are
// snapshotted into the version on save.
export function renderParams(container, state, ui) {
  const params = state.plan.params ?? {};
  const frag = document.createDocumentFragment();
  const head = el("h4", {}, "Cruise parameters ");
  const lock = el("button", { class: "mini", title: ui.unlocked ? "lock" : "unlock to edit", onclick: () => {
    ui.unlocked = !ui.unlocked;
    renderParams(container, state, ui);
  } }, ui.unlocked ? "🔓" : "🔒");
  head.append(lock);
  frag.append(head);
  const t = el("table", { class: "fields" });
  const addField = (path, value, label, unit) => {
    let input;
    if (typeof value === "boolean") {
      input = checkbox(value, (v) => state.apply("params", (p) => setPath(p.params, path, v)));
    } else if (path[path.length - 1] === "zone_mode") {
      input = selectField(value ?? "soft", ["soft", "hard"], (v) => state.apply("params", (p) => setPath(p.params, path, v)));
    } else {
      input = numberField(value, Number.isInteger(value) ? 1 : 0.1, (v) => state.apply("params", (p) => setPath(p.params, path, v)));
    }
    if (!ui.unlocked) input.disabled = true;
    t.append(row(label, input, unit ? ` ${unit}` : ""));
  };
  for (const [k, v] of Object.entries(params)) {
    if (typeof v === "object" && v !== null) {
      t.append(el("tr", {}, el("td", { class: "group", colspan: "2" }, k)));
      for (const [k2, v2] of Object.entries(v)) addField([k, k2], v2, k2.replaceAll("_", " "));
    } else {
      const [label, unit] = PARAM_LABELS[k] ?? [k.replaceAll("_", " "), ""];
      addField([k], v, label, unit);
    }
  }
  frag.append(t);
  container.replaceChildren(frag);
}

function setPath(obj, path, value) {
  let o = obj;
  for (const k of path.slice(0, -1)) o = o[k];
  o[path[path.length - 1]] = value;
}

const VERSIONS_SHOWN = 5;

// handlers: {open(version), compare(version | null), restore(version), toggleAll()}
// Shows the newest VERSIONS_SHOWN versions plus the current, viewed and
// compared ones, with a gap marker where versions are skipped, unless
// ui.versionsAll is set. The list keeps its scroll position across a rebuild.
export function renderVersions(container, cruise, ui, handlers) {
  const frag = document.createDocumentFragment();
  frag.append(el("h4", {}, "Versions"));
  const list = el("div", { class: "versions" });
  const scrollTop = container.querySelector(".versions")?.scrollTop ?? 0;
  const all = cruise?.versions ?? [];
  const { rows, hidden } = visibleVersions(all, {
    current: cruise?.current_version,
    viewing: ui.viewing,
    compare: ui.compare,
    all: ui.versionsAll,
    shown: VERSIONS_SHOWN,
  });
  for (const v of rows) {
    if (v.gap) {
      list.append(el("div", { class: "version gap hint" }, `${v.gap} hidden`));
      continue;
    }
    const line = el("div", { class: `version${v.version === cruise.current_version ? " current" : ""}${v.version === ui.viewing ? " viewing" : ""}` });
    line.append(
      el("span", { class: "vnum" }, `v${v.version}`),
      " ",
      el("span", { class: "hint" }, `${fmtTime(v.saved_at)} ${v.author}`),
      " ",
      el("span", {}, v.message),
      " ",
      el("button", { class: "mini", title: "open read-only", onclick: () => handlers.open(v.version) }, "open"),
      el("button", { class: `mini${ui.compare === v.version ? " on" : ""}`, title: "show as ghosts and list the differences", onclick: () => handlers.compare(ui.compare === v.version ? null : v.version) }, "compare"),
      el("button", { class: "mini", title: "save this version as a new one", onclick: () => handlers.restore(v.version) }, "restore"),
    );
    list.append(line);
  }
  frag.append(list);
  if (hidden > 0 || (ui.versionsAll && all.length > VERSIONS_SHOWN)) {
    const label = ui.versionsAll ? "show fewer" : `show all ${all.length}`;
    frag.append(el("button", { class: "mini", onclick: () => handlers.toggleAll() }, label));
  }
  container.replaceChildren(frag);
  list.scrollTop = scrollTop;
}

export function renderDiff(container, current, other, otherVersion) {
  if (!other) {
    container.replaceChildren();
    return;
  }
  const d = diffPlans(other, current);
  const nameOf = (id) => current.items.find((x) => x.id === id)?.name ?? other.items.find((x) => x.id === id)?.name ?? id;
  const frag = document.createDocumentFragment();
  frag.append(el("h4", {}, `Compared with v${otherVersion}`));
  const lines = [];
  for (const id of d.added) lines.push(`added ${nameOf(id)}`);
  for (const id of d.removed) lines.push(`removed ${nameOf(id)}`);
  for (const m of d.moved) lines.push(`moved ${nameOf(m.id)} by ${m.distance_nm.toFixed(2)} nm`);
  if (d.reordered.length) lines.push(`reordered: ${d.reordered.map(nameOf).join(", ")}`);
  for (const c of d.changed) lines.push(`changed ${nameOf(c.id)}: ${c.fields.join(", ")}`);
  if (!lines.length) lines.push("no differences");
  for (const l of lines) frag.append(el("div", { class: "diff-line" }, l));
  container.replaceChildren(frag);
}

export { newItem };
