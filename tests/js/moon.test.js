import test from "node:test";
import assert from "node:assert/strict";
import { moonTitle } from "../../src/modcruise/web/static/items.js";

test("a day after new moon is nearer springs", () => {
  assert.match(moonTitle({ phase: 1 }), /^1\.1 d after new moon, 6\.3 d before first quarter: nearer springs\./);
});

test("just before first quarter is nearer neaps", () => {
  assert.match(moonTitle({ phase: 6 }), /after new moon, 1\.1 d before first quarter: nearer neaps\./);
});

test("after last quarter wraps to new moon", () => {
  assert.match(moonTitle({ phase: 27 }), /after last quarter, 1\.1 d before new moon: nearer springs\./);
});
