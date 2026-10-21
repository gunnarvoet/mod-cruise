// Small helpers over plan items shared by the schedule column, the panels, and the map.

import { newId } from "./geo.js";

// Remove items by id. The anchor goes with its item, so the plan stays valid: every
// compute validates that the anchor names an item.
export function removeItems(plan, ids) {
  const gone = ids instanceof Set ? ids : new Set(ids);
  plan.items = plan.items.filter((it) => !gone.has(it.id));
  if (plan.anchor && gone.has(plan.anchor.item_id)) plan.anchor = null;
  return plan;
}

// A new array with fromId moved before toId, or to the end when toId is null. The same
// array comes back when there is nothing to do.
export function reorder(items, fromId, toId) {
  if (fromId === toId) return items;
  const from = items.findIndex((it) => it.id === fromId);
  if (from < 0) return items;
  if (toId !== null && !items.some((it) => it.id === toId)) return items;
  const out = items.slice();
  const [moved] = out.splice(from, 1);
  const to = toId === null ? out.length : out.findIndex((it) => it.id === toId);
  out.splice(to, 0, moved);
  return out;
}

// Insert new items after the first selected item, or at the end when nothing is selected
// or the selected id is not in the plan. Mutates plan.items; call it inside state.apply.
export function insertAfterSelection(plan, selection, items) {
  const sel = [...selection][0];
  const idx = sel ? plan.items.findIndex((it) => it.id === sel) : -1;
  plan.items.splice(idx >= 0 ? idx + 1 : plan.items.length, 0, ...items);
  return plan;
}

// [[lat, lon], ...] for any item kind; empty for weather blocks.
export function itemPositions(item) {
  if (item.position) return [[item.position.lat, item.position.lon]];
  if (item.kind === "tow") {
    return [
      [item.start.lat, item.start.lon],
      [item.end.lat, item.end.lon],
    ];
  }
  if (item.kind === "hazard") return item.points.map((p) => [p.lat, p.lon]);
  return [];
}

export function fmtHours(h) {
  return h == null ? "" : `${h.toFixed(1)} h`;
}

// "03-02 08:18" from an ISO UTC string.
export function fmtTime(iso) {
  return iso ? `${iso.slice(5, 10)} ${iso.slice(11, 16)}` : "";
}

// "08:18" from an ISO UTC string.
export function fmtClock(iso) {
  return iso ? iso.slice(11, 16) : "";
}

// A FeatureCollection of a line through [[lat, lon], ...] (only with more than one point,
// a one-point LineString is invalid GeoJSON) and one Point per vertex. Every feature
// carries `props`; the last point also carries `{ label: lastLabel }` when given.
export function lineCollection(latlons, { props = {}, lastLabel = null } = {}) {
  const coords = latlons.map(([a, b]) => [b, a]);
  const features = [];
  if (coords.length > 1) features.push({ type: "Feature", properties: { ...props }, geometry: { type: "LineString", coordinates: coords } });
  coords.forEach((c, k) => {
    const last = k === coords.length - 1 && lastLabel != null;
    const properties = last ? { ...props, label: lastLabel } : { ...props };
    features.push({ type: "Feature", properties, geometry: { type: "Point", coordinates: c } });
  });
  return { type: "FeatureCollection", features };
}

// Moon tooltip from the server's phase on astral's 0 to 28 scale (0 new, 7 first
// quarter, 14 full, 21 last): the last and next principal phase, and whether the
// forcing is nearer springs or neaps. The tide itself lags by a day or two.
const MOON_DAYS = 29.530589 / 28;
const MOON_PHASES = ["new moon", "first quarter", "full moon", "last quarter"];

export function moonTitle(moon) {
  const k = Math.floor(moon.phase / 7) % 4;
  const since = (moon.phase - 7 * k) * MOON_DAYS;
  const until = (7 * (k + 1) - moon.phase) * MOON_DAYS;
  const nearest = since <= until ? k : k + 1;
  const tide = nearest % 2 === 0 ? "springs" : "neaps";
  return `${since.toFixed(1)} d after ${MOON_PHASES[k]}, ${until.toFixed(1)} d before ${MOON_PHASES[(k + 1) % 4]}: nearer ${tide}. The tide lags the moon by a day or two, depending on place.`;
}

export function kindSummary(item, params) {
  switch (item.kind) {
    case "port":
      return item.arrive ? `port, fixed ${fmtTime(item.arrive)}` : "port";
    case "waypoint":
      return item.pinned ? "waypoint, pinned" : "waypoint";
    case "station": {
      if (!item.work?.length) return "station";
      return item.work
        .map((w) => {
          if (w.kind === "ctd") {
            const d = w.cast_depth ?? (item.depth != null ? item.depth - (params?.ctd?.bottom_altitude_m ?? 10) : null);
            return d == null ? "CTD" : `CTD ${Math.round(d)} m`;
          }
          if (w.kind === "micro") return `micro ${w.profiles ?? params?.micro?.profiles ?? "?"}`;
          return w.label ? `custom: ${w.label}` : "custom";
        })
        .join(", ");
    }
    case "mooring":
      return `mooring ${item.action}`;
    case "tow":
      return `tow${item.tow_speed_kn ? ` @ ${item.tow_speed_kn} kn` : ""}`;
    case "weather":
      return `weather ${item.hours} h`;
    case "hazard":
      return `hazard (${item.points.length} pt)`;
    default:
      return item.kind;
  }
}

// A new item of a kind at a position, with the fields the library requires.
export function newItem(kind, name, lat, lon) {
  const base = { id: newId(name), name, priority: "essential", daylight_only: false, extra_hours: 0, note: "", actual: { arrived: null, departed: null } };
  const pos = { lat, lon };
  switch (kind) {
    case "port":
      return { ...base, kind, position: pos, depart: null };
    case "waypoint":
      return { ...base, kind, position: pos };
    case "station":
      return { ...base, kind, position: pos, depth: null, depth_source: "grid", depth_grid: null, work: [{ kind: "ctd", cast_depth: null, bottles: null, profiles: null, hours: null, label: "" }] };
    case "mooring":
      return { ...base, kind, position: pos, depth: null, depth_source: "grid", depth_grid: null, action: "deploy", mooring_id: name, watch_radius_nm: null, zone_mode: null };
    case "tow":
      return { ...base, kind, start: pos, end: { lat, lon: lon + 0.1 }, tow_speed_kn: null };
    case "weather":
      return { ...base, kind, hours: 12 };
    case "hazard":
      return { ...base, kind, points: [pos], standoff_nm: null, zone_mode: null };
    default:
      throw new Error(`unknown kind ${kind}`);
  }
}

// The next free name with a prefix, like S07 after S06.
export function nextName(plan, prefix) {
  let n = 0;
  const literal = prefix.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"); // "S(" is a prefix, not a group
  const re = new RegExp(`^${literal}(\\d+)$`);
  for (const it of plan.items) {
    const m = it.name.match(re);
    if (m) n = Math.max(n, parseInt(m[1], 10));
  }
  return `${prefix}${String(n + 1).padStart(2, "0")}`;
}

export const KIND_PREFIX = { port: "P", waypoint: "W", station: "S", mooring: "M", tow: "T", weather: "WX", hazard: "H" };
