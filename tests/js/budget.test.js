import test from "node:test";
import assert from "node:assert/strict";
import { daySegments, lightMarks } from "../../src/modcruise/web/static/budget.js";

const DAY = Date.UTC(2026, 10, 5);

test("light bands become left and width percentages", () => {
  const { bands } = lightMarks(DAY, { bands: [[0, 0.25], [0.75, 1]], rise: [], set: [] });
  assert.deepEqual(bands, [
    { left: "0.00", width: "25.00" },
    { left: "75.00", width: "25.00" },
  ]);
});

test("sunrise and sunset lines carry their UTC time", () => {
  const { lines } = lightMarks(DAY, { bands: [], rise: [6 / 24], set: [18.5 / 24] });
  assert.deepEqual(lines, [
    { kind: "rise", left: "25.00", title: "sunrise 06:00 UTC" },
    { kind: "set", left: "77.08", title: "sunset 18:30 UTC" },
  ]);
});

test("a day missing from result.daylight draws nothing", () => {
  assert.deepEqual(lightMarks(DAY, undefined), { bands: [], lines: [] });
});

const row = (name, kind, arrive, depart, idle = 0) => ({ name, kind, arrive, depart, idle_hours: idle });
const day = Date.UTC(2027, 2, 1);

test("a row spanning midnight is a busy segment in both days", () => {
  const rows = [row("S1", "station", "2027-03-01T18:00:00Z", "2027-03-02T06:00:00Z")];
  const d1 = daySegments(rows, day);
  const d2 = daySegments(rows, day + 86_400_000);
  assert.deepEqual(d1.busy, [{ left: "75.00", width: "25.00", kind: "station", title: "S1 station 03-01T18:00 to 03-02T06:00 UTC" }]);
  assert.deepEqual(d2.busy, [{ left: "0.00", width: "25.00", kind: "station", title: "S1 station 03-01T18:00 to 03-02T06:00 UTC" }]);
  assert.deepEqual(d1.free, []);
});

test("free time before a fixed arrival is its own segment named after the next row", () => {
  const rows = [
    row("S1", "station", "2027-03-01T06:00:00Z", "2027-03-01T12:00:00Z", 2),
    row("P", "port", "2027-03-01T12:00:00Z", "2027-03-01T12:00:00Z"),
  ];
  const d = daySegments(rows, day);
  assert.deepEqual(d.busy.map((s) => [s.left, s.width]), [["25.00", "16.67"]]);
  assert.deepEqual(d.free, [{ left: "41.67", width: "8.33", title: "free 2.0 h at S1 before P" }]);
});

test("a segment shorter than the minimum width is widened", () => {
  const rows = [row("W", "waypoint", "2027-03-01T06:00:00Z", "2027-03-01T06:01:00Z")];
  assert.equal(daySegments(rows, day).busy[0].width, "0.30");
});
