import { test } from "node:test";
import assert from "node:assert/strict";

import {
  bearingDeg,
  destination,
  distanceNm,
  formatLat,
  formatLon,
  fromLocal,
  intermediate,
  newId,
  normalizeLon,
  parseCoord,
  toLocal,
} from "../../src/modcruise/web/static/geo.js";

const close = (a, b, tol) => assert.ok(Math.abs(a - b) <= tol, `${a} vs ${b}`);

test("distance of one degree is 60.04 nm", () => {
  close(distanceNm(0, 0, 1, 0), 60.04, 0.01);
  close(distanceNm(0, 0, 0, 1), 60.04, 0.01);
  assert.equal(distanceNm(35.2, -28.6, 35.2, -28.6), 0);
});

test("bearings north and east", () => {
  close(bearingDeg(0, 0, 1, 0), 0, 1e-6);
  close(bearingDeg(0, 0, 0, 1), 90, 1e-6);
});

test("destination and intermediate match the python numbers", () => {
  const [lat, lon] = destination(0, 0, 90, 60.04);
  close(lat, 0, 1e-6);
  close(lon, 1.0, 1e-3);
  const [mlat, mlon] = intermediate(0, 0, 2, 0, 0.5);
  close(mlat, 1.0, 1e-9);
  close(mlon, 0.0, 1e-9);
});

test("normalizeLon wraps into [-180, 180)", () => {
  close(normalizeLon(190), -170, 1e-9);
  assert.equal(normalizeLon(180), -180);
});

test("parseCoord accepts both formats and rejects junk", () => {
  close(parseCoord("35 12.4 N"), 35.2067, 1e-4);
  close(parseCoord("35°12.4'N"), 35.2067, 1e-4);
  close(parseCoord("028 40.10 W"), -28.6683, 1e-4);
  close(parseCoord("-28.6683"), -28.6683, 1e-9);
  close(parseCoord("28.5 S"), -28.5, 1e-9);
  assert.throws(() => parseCoord("abc"));
  assert.throws(() => parseCoord("35.5 12 N")); // fractional degrees with minutes
  assert.throws(() => parseCoord("35 61 N")); // minutes out of range
});

test("format matches the python strings", () => {
  assert.equal(formatLon(-28.6683, "dm"), "028° 40.10' W");
  assert.equal(formatLat(35.2067, "dm"), "35° 12.40' N");
  assert.equal(formatLat(35.2067, "decimal"), "35.2067");
  assert.equal(formatLon(-28.6683, "decimal"), "-28.6683");
});

test("newId slugs the name and appends four hex characters", () => {
  assert.match(newId("OBS 4"), /^obs-4-[0-9a-f]{4}$/);
  assert.notEqual(newId("OBS 4"), newId("OBS 4"));
  assert.match(newId("  "), /^item-[0-9a-f]{4}$/);
});

test("local frame round trip", () => {
  const [[x, y]] = toLocal([[1, 1]], 0, 0);
  close(x, 60, 1e-9);
  close(y, 60, 1e-9);
  const [lat, lon] = fromLocal([x, y], 0, 0);
  close(lat, 1, 1e-9);
  close(lon, 1, 1e-9);
});
