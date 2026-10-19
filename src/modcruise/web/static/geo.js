// Geodesy and coordinate text, mirroring geo.py so the browser and the server
// agree. Pure functions, no DOM: tested with the node test runner.

export const EARTH_RADIUS_KM = 6371.0;
export const KM_PER_NM = 1.852;
export const NM_PER_DEG = 60.0;

const rad = (d) => (d * Math.PI) / 180;
const deg = (r) => (r * 180) / Math.PI;

export function normalizeLon(lon) {
  return ((((lon + 180) % 360) + 360) % 360) - 180;
}

export function distanceNm(lat1, lon1, lat2, lon2) {
  const p1 = rad(lat1);
  const p2 = rad(lat2);
  const dp = p2 - p1;
  const dl = rad(lon2 - lon1);
  const a = Math.sin(dp / 2) ** 2 + Math.cos(p1) * Math.cos(p2) * Math.sin(dl / 2) ** 2;
  return (2 * EARTH_RADIUS_KM * Math.asin(Math.sqrt(a))) / KM_PER_NM;
}

export function bearingDeg(lat1, lon1, lat2, lon2) {
  const p1 = rad(lat1);
  const p2 = rad(lat2);
  const dl = rad(lon2 - lon1);
  const x = Math.sin(dl) * Math.cos(p2);
  const y = Math.cos(p1) * Math.sin(p2) - Math.sin(p1) * Math.cos(p2) * Math.cos(dl);
  return ((deg(Math.atan2(x, y)) % 360) + 360) % 360;
}

export function destination(lat, lon, bearing, distance) {
  const delta = (distance * KM_PER_NM) / EARTH_RADIUS_KM;
  const p1 = rad(lat);
  const l1 = rad(lon);
  const th = rad(bearing);
  const p2 = Math.asin(
    Math.sin(p1) * Math.cos(delta) + Math.cos(p1) * Math.sin(delta) * Math.cos(th),
  );
  const l2 =
    l1 +
    Math.atan2(
      Math.sin(th) * Math.sin(delta) * Math.cos(p1),
      Math.cos(delta) - Math.sin(p1) * Math.sin(p2),
    );
  return [deg(p2), normalizeLon(deg(l2))];
}

export function intermediate(lat1, lon1, lat2, lon2, f) {
  const p1 = rad(lat1);
  const l1 = rad(lon1);
  const p2 = rad(lat2);
  const l2 = rad(lon2);
  const a = Math.sin((p2 - p1) / 2) ** 2 + Math.cos(p1) * Math.cos(p2) * Math.sin((l2 - l1) / 2) ** 2;
  const delta = 2 * Math.asin(Math.sqrt(a));
  if (delta === 0) return [lat1, lon1];
  const wa = Math.sin((1 - f) * delta) / Math.sin(delta);
  const wb = Math.sin(f * delta) / Math.sin(delta);
  const x = wa * Math.cos(p1) * Math.cos(l1) + wb * Math.cos(p2) * Math.cos(l2);
  const y = wa * Math.cos(p1) * Math.sin(l1) + wb * Math.cos(p2) * Math.sin(l2);
  const z = wa * Math.sin(p1) + wb * Math.sin(p2);
  return [deg(Math.atan2(z, Math.hypot(x, y))), normalizeLon(deg(Math.atan2(y, x)))];
}

const HEMI = { N: 1, S: -1, E: 1, W: -1 };

// Decimal degrees ("-28.6683"), degrees and decimal minutes with an optional
// hemisphere ("35 12.4 N", "35°12.4'N", "028 40.10 W"), or decimal degrees with
// a hemisphere ("28.5 S"). Throws on anything else.
export function parseCoord(text) {
  const cleaned = String(text)
    .trim()
    .toUpperCase()
    .replace(/[°'′"]/g, " ");
  const m = cleaned.match(/^\s*(-?\d+(?:\.\d+)?)\s*(\d+(?:\.\d+)?)?\s*([NSEW])?\s*$/);
  if (!m) throw new Error(`not a coordinate: ${text}`);
  const d = parseFloat(m[1]);
  const minutes = m[2] === undefined ? 0 : parseFloat(m[2]);
  if (m[2] !== undefined) {
    if (!Number.isInteger(d)) throw new Error(`fractional degrees with minutes: ${text}`);
    if (minutes < 0 || minutes >= 60) throw new Error(`minutes out of range: ${text}`);
  }
  let sign = d < 0 || Object.is(d, -0) ? -1 : 1;
  const value = Math.abs(d) + minutes / 60;
  if (m[3] !== undefined) sign *= HEMI[m[3]];
  return sign * value;
}

function formatDm(value, pos, neg, degWidth) {
  const hemi = value >= 0 ? pos : neg;
  value = Math.abs(value);
  let d = Math.floor(value);
  let minutes = (value - d) * 60;
  if (Math.round(minutes * 100) / 100 >= 60) {
    d += 1;
    minutes = 0;
  }
  return `${String(d).padStart(degWidth, "0")}° ${minutes.toFixed(2).padStart(5, "0")}' ${hemi}`;
}

export function formatLat(lat, fmt) {
  return fmt === "decimal" ? lat.toFixed(4) : formatDm(lat, "N", "S", 2);
}

export function formatLon(lon, fmt) {
  return fmt === "decimal" ? lon.toFixed(4) : formatDm(lon, "E", "W", 3);
}

// A readable, unique item id: the slugged name plus four random hex characters.
export function newId(name) {
  const slug =
    String(name)
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, "-")
      .replace(/^-+|-+$/g, "") || "item";
  const bytes = new Uint8Array(2);
  crypto.getRandomValues(bytes);
  const hex = Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
  return `${slug}-${hex}`;
}

// A flat frame in nautical miles about a reference point, for moving and
// rotating a group of items together.
export function toLocal(points, lat0, lon0) {
  const k = Math.cos(rad(lat0)) * NM_PER_DEG;
  return points.map(([lat, lon]) => [(lon - lon0) * k, (lat - lat0) * NM_PER_DEG]);
}

export function fromLocal([x, y], lat0, lon0) {
  const k = Math.cos(rad(lat0)) * NM_PER_DEG;
  return [lat0 + y / NM_PER_DEG, normalizeLon(lon0 + x / k)];
}
