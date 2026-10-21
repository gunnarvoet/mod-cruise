// A bottom profile as inline SVG: distance along the line on x in nautical
// miles, depth on y positive down, with the grid changes marked.

import { distanceNm } from "./geo.js";

const NS = "http://www.w3.org/2000/svg";

function svgEl(tag, attrs = {}) {
  const e = document.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v);
  return e;
}

// rows: [{lat, lon, depth, grid}], as /api/profile returns them.
export function renderProfile(container, rows, title = "Bottom profile") {
  container.replaceChildren();
  const head = document.createElement("div");
  head.className = "tools";
  const h = document.createElement("h4");
  h.textContent = title;
  const close = document.createElement("button");
  close.className = "mini";
  close.textContent = "×";
  close.addEventListener("click", () => container.replaceChildren());
  head.append(h, close);
  container.append(head);
  if (!rows?.length) {
    container.append("no profile");
    return;
  }
  const dist = [0];
  for (let k = 1; k < rows.length; k++) {
    dist.push(dist[k - 1] + distanceNm(rows[k - 1].lat, rows[k - 1].lon, rows[k].lat, rows[k].lon));
  }
  const depths = rows.map((r) => r.depth).filter((v) => v != null);
  const W = 900;
  const H = 200;
  const m = { l: 50, r: 16, t: 10, b: 24 };
  const dmax = Math.max(...depths, 10);
  const dmin = Math.min(0, ...depths);
  const total = dist[dist.length - 1] || 1;
  const x = (d) => m.l + ((W - m.l - m.r) * d) / total;
  const y = (v) => m.t + ((H - m.t - m.b) * (v - dmin)) / (dmax - dmin);
  const svg = svgEl("svg", { viewBox: `0 0 ${W} ${H}`, class: "profile-svg" });
  // axes; the colors come from the .profile rules in style.css so they follow the theme
  svg.append(svgEl("line", { x1: m.l, y1: m.t, x2: m.l, y2: H - m.b, class: "axis" }));
  svg.append(svgEl("line", { x1: m.l, y1: H - m.b, x2: W - m.r, y2: H - m.b, class: "axis" }));
  for (const v of niceTicks(dmin, dmax, 4)) {
    const t = svgEl("text", { x: m.l - 4, y: y(v) + 4, "text-anchor": "end", "font-size": 10 });
    t.textContent = `${Math.round(v)} m`;
    svg.append(t);
    svg.append(svgEl("line", { x1: m.l, y1: y(v), x2: W - m.r, y2: y(v), class: "gridline" }));
  }
  for (const dd of niceTicks(0, total, 6)) {
    const t = svgEl("text", { x: x(dd), y: H - m.b + 14, "text-anchor": "middle", "font-size": 10 });
    t.textContent = `${dd.toFixed(1)} nm`;
    svg.append(t);
  }
  // the bottom, broken where no grid answers
  let pts = [];
  const flush = () => {
    if (pts.length > 1) svg.append(svgEl("polyline", { points: pts.join(" "), class: "bottom" }));
    pts = [];
  };
  rows.forEach((r, k) => {
    if (r.depth == null) flush();
    else pts.push(`${x(dist[k]).toFixed(1)},${y(r.depth).toFixed(1)}`);
  });
  flush();
  // grid changes, labels on alternating rows so close changes stay readable
  let nlab = 0;
  rows.forEach((r, k) => {
    if (k > 0 && r.grid !== rows[k - 1].grid) {
      nlab++;
      svg.append(svgEl("line", { x1: x(dist[k]), y1: m.t, x2: x(dist[k]), y2: H - m.b, class: "change" }));
      const t = svgEl("text", { x: x(dist[k]) + 3, y: m.t + 10 + (nlab % 2) * 11, "font-size": 10, class: "change" });
      t.textContent = r.grid ?? "no grid";
      svg.append(t);
    }
  });
  const first = svgEl("text", { x: m.l + 3, y: m.t + 10, "font-size": 10, class: "change" });
  first.textContent = rows[0].grid ?? "no grid";
  svg.append(first);
  const wrap = document.createElement("div");
  wrap.className = "profile";
  wrap.append(svg);
  container.append(wrap);
  const stats = document.createElement("div");
  stats.className = "hint";
  stats.textContent = depths.length
    ? `${total.toFixed(1)} nm, depth ${Math.round(Math.min(...depths))} to ${Math.round(Math.max(...depths))} m`
    : `${total.toFixed(1)} nm, no depth data`;
  container.append(stats);
}

function niceTicks(lo, hi, n) {
  const span = hi - lo || 1;
  const raw = span / n;
  const mag = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 5, 10].map((s) => s * mag).find((s) => s >= raw) ?? mag * 10;
  const out = [];
  for (let v = Math.ceil(lo / step) * step; v <= hi + 1e-9; v += step) out.push(v);
  return out;
}
