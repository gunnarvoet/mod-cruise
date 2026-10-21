// The time budget strip: hour sums by category and one bar per UTC day with
// the items as blocks, free time before fixed arrivals hatched, daylight at the
// ship position shaded, and the moon glyph.

import { moonTitle } from "./items.js";

const KIND_COLOR = {
  port: "#8a8a8a",
  waypoint: "#aaaaaa",
  station: "#9ecae1",
  mooring: "#ffd166",
  tow: "#7bd88f",
  weather: "#ff6b6b",
  hazard: "#555555",
};

const DAY_MS = 86_400_000;

const el = (tag, attrs = {}, ...children) => {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "class") node.className = v;
    else if (k === "style") node.style.cssText = v;
    else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
    else if (v !== null && v !== undefined) node.setAttribute(k, v);
  }
  for (const c of children) if (c !== null && c !== undefined) node.append(c);
  return node;
};

const h = (v) => `${(v ?? 0).toFixed(1)} h`;

function dayStartUtc(iso) {
  const d = new Date(iso);
  return Date.UTC(d.getUTCFullYear(), d.getUTCMonth(), d.getUTCDate());
}

// The light bands and the sunrise and sunset lines of one UTC day, as CSS
// percentages, from the day's entry in result.daylight.
export function lightMarks(day, light) {
  const pct = (x) => (x * 100).toFixed(2);
  const bands = (light?.bands ?? []).map(([a, c]) => ({ left: pct(a), width: pct(c - a) }));
  const lines = ["rise", "set"].flatMap((kind) =>
    (light?.[kind] ?? []).map((f) => ({ kind, left: pct(f), title: `sun${kind} ${new Date(day + f * DAY_MS).toISOString().slice(11, 16)} UTC` })),
  );
  return { bands, lines };
}

export function renderBudget(container, result, onClose) {
  container.replaceChildren();
  const head = el("div", { class: "tools" }, el("h4", {}, "Time budget"));
  if (onClose) head.append(el("button", { class: "mini", onclick: onClose }, "×"));
  container.append(head);
  const b = result?.budget;
  if (!b || !result.rows?.length) {
    container.append(el("div", { class: "hint" }, result?.error ?? "no schedule"));
    return;
  }
  const work = Object.entries(b.work_hours ?? {}).map(([k, v]) => `${k} ${h(v)}`);
  const margin = result.margin_hours == null ? "no allowed end" : `margin ${result.margin_hours >= 0 ? "+" : ""}${h(result.margin_hours)}`;
  const summary = el("div", { class: "budget-summary" }, [`steam ${h(b.steam_hours)}`, ...work, `settle ${h(b.settle_hours)}`, `weather ${h(b.weather_hours)}`, ...(b.idle_hours > 0 ? [`free ${h(b.idle_hours)}`] : []), `total ${h(b.total_hours)}`, margin].join(" · "));
  container.append(summary);

  const wrap = el("div", { class: "budget" });
  const rows = result.rows;
  const t0 = dayStartUtc(new Date(rows[0].depart).getTime() - rows[0].idle_hours * 3_600_000);
  const tEnd = new Date(result.end).getTime();
  const moonByDay = new Map((result.moon?.by_day ?? []).map((m) => [m.date, m]));
  for (let day = t0; day <= tEnd; day += DAY_MS) {
    const date = new Date(day).toISOString().slice(0, 10);
    const moon = moonByDay.get(date);
    const label = el("div", { class: "day-label" }, date.slice(5), " ", new Date(day).toLocaleDateString("en-US", { weekday: "short", timeZone: "UTC" }));
    if (moon) label.append(" ", el("span", { class: "moon", title: moonTitle(moon) }, moon.glyph));
    const bar = el("div", { class: "bar" });
    const marks = lightMarks(day, result.daylight?.[date]);
    for (const b of marks.bands) bar.append(el("div", { class: "daylight", style: `left:${b.left}%;width:${b.width}%` }));
    rows.forEach((r, i) => {
      const ra = new Date(r.arrive).getTime();
      const rd = new Date(r.depart).getTime();
      // the item's free time is the end of its interval, up to its departure
      const busyEnd = rd - r.idle_hours * 3_600_000;
      if (r.idle_hours > 0) {
        const from = Math.max(busyEnd, day);
        const to = Math.min(rd, day + DAY_MS);
        if (to > from) {
          const left = ((from - day) / DAY_MS) * 100;
          const width = Math.max(((to - from) / DAY_MS) * 100, 0.3);
          const before = rows[i + 1] ? ` before ${rows[i + 1].name}` : "";
          bar.append(el("div", { class: "seg free", title: `free ${h(r.idle_hours)} at ${r.name}${before}`, style: `left:${left.toFixed(2)}%;width:${width.toFixed(2)}%` }));
        }
      }
      const from = Math.max(ra, day);
      const to = Math.min(busyEnd, day + DAY_MS);
      if (to <= from) return;
      const left = ((from - day) / DAY_MS) * 100;
      const width = Math.max(((to - from) / DAY_MS) * 100, 0.3);
      bar.append(el("div", { class: "seg", title: `${r.name} ${r.kind} ${r.arrive.slice(5, 16)} to ${r.depart.slice(5, 16)} UTC`, style: `left:${left.toFixed(2)}%;width:${width.toFixed(2)}%;background:${KIND_COLOR[r.kind] ?? "#777"}` }));
    });
    for (const l of marks.lines) bar.append(el("div", { class: `sunline ${l.kind}`, title: l.title, style: `left:${l.left}%` }));
    wrap.append(el("div", { class: "day" }, label, bar));
  }
  container.append(wrap);
  const legend = el("div", { class: "hint" }, "bars are UTC days, the light band is daylight at the ship position with lines at sunrise and sunset, blocks are items by kind: ", ...Object.entries(KIND_COLOR).flatMap(([k, c]) => [el("span", { class: "swatch", style: `background:${c}` }), ` ${k} `]), el("span", { class: "swatch free" }), " free");
  container.append(legend);
}
