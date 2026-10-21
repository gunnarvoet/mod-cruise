// The info card for one plan item on the ship page: a title and labeled lines from
// the item, its projected schedule row, and the plan parameters. Pure, so the node
// tests cover it; ship.js turns it into the map popup.

import { formatLat, formatLon } from "./geo.js";
import { fmtHours, kindSummary } from "./items.js";

const hhmm = (iso) => (iso ? iso.slice(11, 16) : "");

// "03-02 11:00 UTC · 10:00 local"; the local part only with an offset.
function when(iso, utcOffsetH) {
  if (!iso) return "";
  const utc = `${iso.slice(5, 10)} ${hhmm(iso)} UTC`;
  if (!utcOffsetH) return utc;
  return `${utc} · ${hhmm(new Date(Date.parse(iso) + utcOffsetH * 3600000).toISOString())} local`;
}

function minutes(h) {
  const total = Math.round(Math.abs(h) * 60);
  const hh = Math.floor(total / 60);
  const mm = total % 60;
  return hh ? `${hh} h ${String(mm).padStart(2, "0")} min` : `${mm} min`;
}

function pos(p, coords) {
  return `${formatLat(p.lat, coords)} ${formatLon(p.lon, coords)}`;
}

// Where the card points on the map, as [lat, lon]: the item's own position, a tow's
// start, a hazard's first point, or for a weather block the scheduled ship position.
export function infoAnchor(item, row) {
  if (item.position) return [item.position.lat, item.position.lon];
  if (item.kind === "tow") return [item.start.lat, item.start.lon];
  if (item.kind === "hazard") return [item.points[0].lat, item.points[0].lon];
  const p = row?.arrive_position;
  return p ? [p.lat, p.lon] : null;
}

/**
 * The card for an item.
 *
 * @param {object} item - the plan item
 * @param {object|null} row - its projected schedule row, null for a hazard
 * @param {object} params - the plan parameters, for default depths and profiles
 * @param {{coords: string, utcOffsetH: number}} opts
 * @returns {{title: string, lines: [string, string][]}}
 */
export function itemInfo(item, row, params, { coords = "dm", utcOffsetH = 0 } = {}) {
  const lines = [];
  const add = (label, text) => {
    if (text) lines.push([label, text]);
  };
  add("work", kindSummary(item, params));
  if (item.kind === "tow") {
    add("start", pos(item.start, coords));
    add("end", pos(item.end, coords));
    add("speed", `${item.tow_speed_kn ?? params?.tow?.speed_kn ?? "?"} kn`);
  } else if (item.position) {
    add("position", pos(item.position, coords));
  }
  if (item.depth != null) add("depth", `${Math.round(item.depth)} m`);
  if (item.kind === "mooring") add("mooring", item.mooring_id);
  if (item.kind === "hazard") {
    add("points", String(item.points.length));
    add("standoff", `${item.standoff_nm ?? params?.hazard?.standoff_nm ?? "?"} nm`);
  }
  if (row) {
    const done = row.frozen || row.inferred_departed;
    add("arrive", when(row.arrive, utcOffsetH) + (row.inferred_arrived ? " (inferred)" : ""));
    if (row.work_hours > 0) add("duration", fmtHours(row.work_hours));
    add(done ? "left" : "depart", when(row.depart, utcOffsetH) + (row.inferred_departed ? " (inferred)" : ""));
    if (!done && row.delta_hours > 0.05) add("late", `+${minutes(row.delta_hours)} on the saved plan`);
    if (!done && row.delta_hours < -0.05) add("early", `−${minutes(row.delta_hours)} on the saved plan`);
    if (row.idle_hours > 0.05) add("free", `${minutes(row.idle_hours)} before leaving`);
  }
  if (item.priority && item.priority !== "essential") add("priority", item.priority);
  if (item.daylight_only) add("daylight", "daylight only");
  add("note", item.note);
  return { title: `${item.name} · ${item.kind}`, lines };
}
