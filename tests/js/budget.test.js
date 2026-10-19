import test from "node:test";
import assert from "node:assert/strict";
import { daylightBands } from "../../src/modcruise/web/static/budget.js";

test("daylight window inside one UTC day", () => {
  assert.deepEqual(daylightBands(6, 20, 0), [[0.25, 20 / 24]]);
});

test("daylight window shifted by the cruise offset", () => {
  // local 06 to 20 at UTC-1 is 07 to 21 UTC
  assert.deepEqual(daylightBands(6, 20, -1), [[7 / 24, 21 / 24]]);
});

test("daylight window wrapping past midnight UTC splits in two", () => {
  // local 06 to 20 at UTC+10 is 20 to 10 UTC
  assert.deepEqual(daylightBands(6, 20, 10), [[0, 10 / 24], [20 / 24, 1]]);
});
