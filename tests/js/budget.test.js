import test from "node:test";
import assert from "node:assert/strict";
import { lightMarks } from "../../src/modcruise/web/static/budget.js";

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
