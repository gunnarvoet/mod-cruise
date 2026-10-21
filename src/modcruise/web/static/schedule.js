// The left column: the ordered schedule with computed times, add buttons, and
// the plan-level actions.

import { fmtHours, fmtTime, kindSummary, moonTitle, newItem, nextName, reorder, KIND_PREFIX } from "./items.js";

const el = (tag, attrs = {}, ...children) => {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "class") node.className = v;
    else if (k === "dataset") Object.assign(node.dataset, v);
    else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
    else if (v !== null && v !== undefined) node.setAttribute(k, v);
  }
  for (const c of children) if (c !== null && c !== undefined) node.append(c);
  return node;
};

// The row being dragged. Module level: a compute response can re-render the table
// mid-drag, and the drop then lands on rows from the new render.
let dragId = null;

function marginText(result) {
  if (!result || result.margin_hours == null) return null;
  const m = result.margin_hours;
  const span = el("span", { class: m < 0 ? "bad" : "ok" }, `${m >= 0 ? "+" : ""}${m.toFixed(1)} h`);
  return span;
}

// handlers: {center() -> [lat, lon], dropPreview(id) -> Promise<result>, restartFromNow(),
//            toggleBudget(), openImport(), flash(id), fillInferred()}
// live: the live state (projection with per-row lateness and inferred times) or null on shore
export function renderSchedule(container, state, result, handlers, live = null) {
  const plan = state.plan;
  const rowsById = new Map((result?.rows ?? []).map((r) => [r.item_id, r]));
  const projById = new Map((live?.projection?.rows ?? []).map((r) => [r.item_id, r]));
  const violationsById = new Map();
  for (const v of result?.violations ?? []) {
    (violationsById.get(v.item_id) ?? violationsById.set(v.item_id, []).get(v.item_id)).push(v);
  }
  const frag = document.createDocumentFragment();

  const head = el("div", { class: "sched-head" });
  head.append(el("h4", {}, "Schedule"));
  if (result?.error) {
    head.append(el("div", { class: "bad" }, result.error));
  } else if (result) {
    head.append(el("div", {}, `ends ${fmtTime(result.end)}`, result.allowed_end ? ` · allowed ${fmtTime(result.allowed_end)}` : ""));
    const m = marginText(result);
    if (m) head.append(el("div", {}, "margin ", m));
    const free = result.budget?.idle_hours ?? 0;
    if (free > 0) head.append(el("div", { title: "time waiting for fixed arrivals" }, `free ${fmtHours(free)}`));
  }
  frag.append(head);

  const table = el("table", { class: "sched" });
  if (dragId) table.classList.add("dragging"); // a re-render mid-drag keeps the drop target
  table.append(
    el("tr", {}, el("th", {}, "#"), el("th", {}, "item"), el("th", {}, "work"), el("th", {}, "steam"), el("th", {}, "dur"), el("th", {}, "arrive"), el("th", {}, "")),
  );
  let n = 0;
  for (const item of plan.items) {
    if (item.kind === "hazard") continue;
    const row = rowsById.get(item.id);
    const warnings = [...(row?.warnings ?? []), ...(violationsById.get(item.id) ?? []).map((v) => `${v.mode} zone of ${v.zone_name} (${v.what}, ${v.distance_nm.toFixed(2)} nm)`)];
    const hard = (violationsById.get(item.id) ?? []).some((v) => v.mode === "hard");
    const tr = el("tr", {
      class: [state.selection.has(item.id) ? "sel" : "", item.priority === "optional" ? "opt" : "", row?.frozen ? "done" : "", hard ? "hard" : warnings.length ? "warn" : ""].join(" ").trim(),
      draggable: "true",
      dataset: { id: item.id },
      title: warnings.join("\n"),
    });
    tr.addEventListener("click", (ev) => state.select(item.id, ev.shiftKey));
    tr.addEventListener("dragstart", (ev) => {
      dragId = item.id;
      table.classList.add("dragging");
      ev.dataTransfer.effectAllowed = "move";
    });
    tr.addEventListener("dragend", () => {
      dragId = null;
      table.classList.remove("dragging");
      for (const r of container.querySelectorAll("tr.over")) r.classList.remove("over");
    });
    tr.addEventListener("dragover", (ev) => {
      ev.preventDefault();
      tr.classList.add("over");
    });
    tr.addEventListener("dragleave", () => tr.classList.remove("over"));
    tr.addEventListener("drop", (ev) => {
      ev.preventDefault();
      tr.classList.remove("over");
      if (!dragId || dragId === item.id) return;
      const from = dragId;
      dragId = null;
      state.apply("reorder", (p) => {
        p.items = reorder(p.items, from, item.id);
      });
    });
    const moon = result?.moon?.by_item?.[item.id];
    const moonEl = moon ? el("span", { class: "moon", title: moonTitle(moon) }, moon.glyph) : null;
    const dropBtn = el("button", { class: "mini", title: "end time without this item", onclick: async (ev) => {
      ev.stopPropagation();
      const r = await handlers.dropPreview(item.id);
      dropBtn.title = r.error ? r.error : `without ${item.name}: ends ${fmtTime(r.end)}${r.margin_hours != null ? `, margin ${r.margin_hours.toFixed(1)} h` : ""}`;
      dropBtn.textContent = r.error ? "?" : fmtTime(r.end).slice(6);
    } }, "−");
    const proj = projById.get(item.id);
    const late = proj && proj.delta_hours > 0.05 && !proj.frozen ? el("span", { class: "late", title: `projected ${fmtTime(proj.arrive)} from the ship position` }, ` +${fmtHours(proj.delta_hours)}`) : null;
    tr.append(
      el("td", {}, String(n++)),
      el("td", {}, item.name, warnings.length ? el("span", { class: "mark" }, hard ? " ✖" : " ⚠") : null),
      el("td", {}, kindSummary(item, plan.params), moonEl ? " " : "", moonEl),
      el("td", { title: row?.leg_free_hours > 0 ? `free ${fmtHours(row.leg_free_hours)} to lose under way: the item before already left` : null }, row ? fmtHours(row.steam_hours) : "", row?.leg_free_hours > 0 ? el("span", { class: "hint" }, ` +${row.leg_free_hours.toFixed(1)}`) : null),
      el("td", { title: row?.idle_hours > 0 ? `then free ${fmtHours(row.idle_hours)} for the fixed arrival after it` : null }, row ? fmtHours(row.work_hours) : "", row?.idle_hours > 0 ? el("span", { class: "hint" }, ` +${row.idle_hours.toFixed(1)}`) : null),
      el("td", {}, row ? fmtTime(row.arrive) : "", late),
      el("td", {}, dropBtn),
    );
    frag.append(tr);
    table.append(tr);
  }
  // a drop target after the last row, shown only while a drag is under way
  const dropEnd = el("tr", { class: "drop-end" }, el("td", { colspan: "7" }, "drop here to move to the end"));
  dropEnd.addEventListener("dragover", (ev) => {
    ev.preventDefault();
    dropEnd.classList.add("over");
  });
  dropEnd.addEventListener("dragleave", () => dropEnd.classList.remove("over"));
  dropEnd.addEventListener("drop", (ev) => {
    ev.preventDefault();
    dropEnd.classList.remove("over");
    if (!dragId) return;
    const from = dragId;
    dragId = null;
    state.apply("reorder", (p) => {
      p.items = reorder(p.items, from, null);
    });
  });
  table.append(dropEnd);
  frag.append(table);

  const hazards = plan.items.filter((it) => it.kind === "hazard");
  if (hazards.length) {
    const hz = el("div", { class: "hazards" }, el("h4", {}, "Hazards"));
    for (const h of hazards) {
      hz.append(
        el("div", { class: `hazard-row${state.selection.has(h.id) ? " sel" : ""}`, onclick: (ev) => state.select(h.id, ev.shiftKey) }, `${h.name} (${h.points.length} pt${h.points.length > 1 ? "s" : ""})`),
      );
    }
    frag.append(hz);
  }

  const foot = el("div", { class: "sched-foot" });
  const addRow = el("div", { class: "tools" });
  for (const kind of ["port", "station", "mooring", "tow", "waypoint", "weather", "hazard"]) {
    addRow.append(
      el("button", { class: "tool", onclick: async () => {
        const [lat, lon] = handlers.center();
        const name = nextName(plan, KIND_PREFIX[kind]);
        const item = newItem(kind, name, lat, lon);
        if (kind === "station" || kind === "mooring") {
          const d = await handlers.depthAt(lat, lon);
          item.depth = d.depth;
          item.depth_grid = d.grid;
        }
        state.apply(`add ${kind}`, (p) => {
          const sel = [...state.selection][0];
          const idx = sel ? p.items.findIndex((it) => it.id === sel) : -1;
          p.items.splice(idx >= 0 ? idx + 1 : p.items.length, 0, item);
        });
        state.select(item.id);
      } }, `+ ${kind === "weather" ? "wx block" : kind}`),
    );
  }
  foot.append(addRow);
  const actions = el("div", { class: "tools" });
  actions.append(
    el("button", { class: "tool", onclick: () => handlers.openImport() }, "import"),
    el("button", { class: "tool", onclick: () => handlers.toggleBudget() }, "time budget"),
    el("button", { class: "tool", title: "set the current item's departure to now and recompute the rest", onclick: () => handlers.restartFromNow() }, "restart from now"),
  );
  // inferred times from the position log that no editor has filled in yet
  const inferred = live?.projection?.inferred ?? {};
  const pending = plan.items.filter((it) => {
    const inf = inferred[it.id];
    return inf && ((inf.arrived && !it.actual?.arrived) || (inf.departed && !it.actual?.departed));
  });
  if (pending.length) {
    actions.append(
      el("button", { class: "tool inferred", title: `fill arrived and departed for ${pending.map((it) => it.name).join(", ")} from the position log`, onclick: () => handlers.fillInferred() }, `fill inferred times (${pending.length})`),
    );
  }
  foot.append(actions);
  foot.append(el("div", { class: "hint" }, "drag rows to reorder · click to select · shift-click extends"));
  frag.append(foot);

  container.replaceChildren(frag);
}
