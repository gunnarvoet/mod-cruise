// The time budget strip: hour sums by category and one bar per UTC day with
// the items as blocks, the daylight window shaded, and the moon glyph.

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

// Fractions of a UTC day covered by the local daylight window, as [from, to]
// pairs; two pairs when the window wraps past midnight UTC.
export function daylightBands(startHour, endHour, utcOffsetHours) {
  const norm = (x) => ((x % 24) + 24) % 24;
  const a = norm(startHour - utcOffsetHours) / 24;
  const b = norm(endHour - utcOffsetHours) / 24;
  if (a < b) return [[a, b]];
  return [
    [0, b],
    [a, 1],
  ];
}

export function renderBudget(container, result, config, onClose) {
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
  const summary = el("div", { class: "budget-summary" }, [`steam ${h(b.steam_hours)}`, ...work, `settle ${h(b.settle_hours)}`, `weather ${h(b.weather_hours)}`, `total ${h(b.total_hours)}`, margin].join(" · "));
  container.append(summary);

  const wrap = el("div", { class: "budget" });
  const rows = result.rows;
  const t0 = dayStartUtc(rows[0].depart);
  const tEnd = new Date(result.end).getTime();
  const moonByDay = new Map((result.moon?.by_day ?? []).map((m) => [m.date, m]));
  const daylight = config?.params?.daylight ?? {};
  const bands = daylightBands(daylight.start_hour ?? 6, daylight.end_hour ?? 20, config?.utc_offset_hours ?? 0);
  for (let day = t0; day <= tEnd; day += DAY_MS) {
    const date = new Date(day).toISOString().slice(0, 10);
    const moon = moonByDay.get(date);
    const label = el("div", { class: "day-label" }, date.slice(5), " ", new Date(day).toLocaleDateString("en-US", { weekday: "short", timeZone: "UTC" }));
    if (moon) label.append(" ", el("span", { class: "moon", title: `${moon.since_syzygy.toFixed(1)} d since new or full moon. Spring tide lags syzygy by a day or two depending on place.` }, moon.glyph));
    const bar = el("div", { class: "bar" });
    for (const [a, c] of bands) bar.append(el("div", { class: "daylight", style: `left:${(a * 100).toFixed(2)}%;width:${((c - a) * 100).toFixed(2)}%` }));
    for (const r of rows) {
      const ra = new Date(r.arrive).getTime();
      const rd = new Date(r.depart).getTime();
      const from = Math.max(ra, day);
      const to = Math.min(rd, day + DAY_MS);
      if (to <= from) continue;
      const left = ((from - day) / DAY_MS) * 100;
      const width = Math.max(((to - from) / DAY_MS) * 100, 0.3);
      bar.append(el("div", { class: "seg", title: `${r.name} ${r.kind} ${r.arrive.slice(5, 16)} to ${r.depart.slice(5, 16)} UTC`, style: `left:${left.toFixed(2)}%;width:${width.toFixed(2)}%;background:${KIND_COLOR[r.kind] ?? "#777"}` }));
    }
    wrap.append(el("div", { class: "day" }, label, bar));
  }
  container.append(wrap);
  const legend = el("div", { class: "hint" }, "bars are UTC days, the light band is local daylight from the cruise offset, blocks are items by kind: ", ...Object.entries(KIND_COLOR).flatMap(([k, c]) => [el("span", { class: "swatch", style: `background:${c}` }), ` ${k} `]));
  container.append(legend);
}
