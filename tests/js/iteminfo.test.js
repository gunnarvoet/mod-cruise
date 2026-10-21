import { test } from "node:test";
import assert from "node:assert/strict";

import { infoAnchor, itemInfo } from "../../src/modcruise/web/static/iteminfo.js";

const PARAMS = { ctd: { bottom_altitude_m: 10 }, micro: { profiles: 6 }, tow: { speed_kn: 4 }, hazard: { standoff_nm: 0.5 } };
const STATION = {
  id: "s01",
  name: "S01",
  kind: "station",
  priority: "essential",
  daylight_only: false,
  note: "check the winch",
  position: { lat: 0.5, lon: -16.25 },
  depth: 1010,
  work: [{ kind: "ctd", cast_depth: null }, { kind: "micro", profiles: null }],
};
const ROW = {
  item_id: "s01",
  arrive: "2027-03-01T11:00:00Z",
  depart: "2027-03-01T12:27:00Z",
  work_hours: 1.45,
  frozen: false,
  inferred_arrived: false,
  inferred_departed: false,
  delta_hours: 0.5,
  idle_hours: 0,
  arrive_position: { lat: 0.5, lon: -16.25 },
};

test("station card has work, position, depth, times, lateness, and note", () => {
  const info = itemInfo(STATION, ROW, PARAMS, { coords: "decimal", utcOffsetH: -1 });
  const m = Object.fromEntries(info.lines);
  assert.equal(info.title, "S01 · station");
  assert.equal(m.work, "CTD 1000 m, micro 6");
  assert.equal(m.position, "0.5000 -16.2500");
  assert.equal(m.depth, "1010 m");
  assert.equal(m.arrive, "03-01 11:00 UTC · 10:00 local");
  assert.equal(m.depart, "03-01 12:27 UTC · 11:27 local");
  assert.equal(m.duration, "1.4 h");
  assert.equal(m.late, "+30 min on the saved plan");
  assert.equal(m.note, "check the winch");
  assert.equal(m.priority, undefined);
});

test("a done row says left and drops the lateness", () => {
  const m = Object.fromEntries(itemInfo(STATION, { ...ROW, inferred_departed: true }, PARAMS).lines);
  assert.equal(m.left, "03-01 12:27 UTC (inferred)");
  assert.equal(m.depart, undefined);
  assert.equal(m.late, undefined);
});

test("tow card has both ends and the default speed", () => {
  const tow = { id: "t1", name: "T1", kind: "tow", note: "", start: { lat: 1, lon: 0 }, end: { lat: 1, lon: 1 }, tow_speed_kn: null };
  const m = Object.fromEntries(itemInfo(tow, null, PARAMS, { coords: "decimal" }).lines);
  assert.equal(m.start, "1.0000 0.0000");
  assert.equal(m.end, "1.0000 1.0000");
  assert.equal(m.speed, "4 kn");
  assert.deepEqual(infoAnchor(tow, null), [1, 0]);
});

test("a weather block anchors at the scheduled position", () => {
  const wx = { id: "wx", name: "WX", kind: "weather", hours: 12, note: "" };
  assert.deepEqual(infoAnchor(wx, ROW), [0.5, -16.25]);
  assert.equal(infoAnchor(wx, null), null);
});
