import test from "node:test";
import assert from "node:assert/strict";
import { visibleVersions } from "../../src/modcruise/web/static/versions.js";

const v = (n) => ({ version: n });
const versions = (n) => Array.from({ length: n }, (_, k) => v(k + 1));

test("fewer than the limit shows everything and nothing is hidden", () => {
  const { rows, hidden } = visibleVersions(versions(3), { current: 3 });
  assert.deepEqual(rows.map((r) => r.version), [3, 2, 1]);
  assert.equal(hidden, 0);
});

test("the newest five plus kept ones, with gap markers between and after", () => {
  const { rows, hidden } = visibleVersions(versions(30), { current: 30, compare: 3 });
  assert.deepEqual(rows.map((r) => r.version ?? `gap${r.gap}`), [30, 29, 28, 27, 26, "gap22", 3, "gap2"]);
  assert.equal(hidden, 24);
});

test("a kept version already in the newest five adds no row", () => {
  const { rows, hidden } = visibleVersions(versions(6), { current: 6, compare: 6 });
  assert.deepEqual(rows.map((r) => r.version ?? `gap${r.gap}`), [6, 5, 4, 3, 2, "gap1"]);
  assert.equal(hidden, 1);
});

test("hidden versions older than the last kept row get a trailing gap row", () => {
  const { rows, hidden } = visibleVersions(versions(9), { current: 9 });
  assert.deepEqual(rows.map((r) => r.version ?? `gap${r.gap}`), [9, 8, 7, 6, 5, "gap4"]);
  assert.equal(hidden, 4);
});

test("a kept old version right below the newest five needs no gap row", () => {
  const { rows, hidden } = visibleVersions(versions(6), { current: 6, viewing: 1 });
  assert.deepEqual(rows.map((r) => r.version), [6, 5, 4, 3, 2, 1]);
  assert.equal(hidden, 0);
});

test("all shows every version", () => {
  const { rows, hidden } = visibleVersions(versions(8), { current: 8, all: true });
  assert.equal(rows.length, 8);
  assert.equal(hidden, 0);
});
