import { test } from "node:test";
import assert from "node:assert/strict";

import { diffPlans } from "../../src/modcruise/web/static/diff.js";

const st = (id, lat, lon, extra = {}) => ({
  id,
  kind: "station",
  name: id.toUpperCase(),
  position: { lat, lon },
  ...extra,
});

test("diffPlans reports added, removed, moved, reordered, changed", () => {
  const a = { items: [st("s1", 1, 1), st("s2", 2, 1), st("s3", 3, 1), st("s4", 4, 1)] };
  const b = {
    items: [
      st("s2", 2, 1),
      st("s1", 2, 1, { name: "S1b" }),
      st("s3", 3, 1, { actual: { arrived: "2027-03-01T00:00:00Z" } }),
      st("s5", 5, 1),
    ],
  };
  const d = diffPlans(a, b);
  assert.deepEqual(d.added, ["s5"]);
  assert.deepEqual(d.removed, ["s4"]);
  assert.equal(d.moved.length, 1);
  assert.equal(d.moved[0].id, "s1");
  assert.ok(Math.abs(d.moved[0].distance_nm - 60.04) < 0.01);
  assert.deepEqual(d.reordered, ["s1", "s2"]);
  assert.deepEqual(d.changed, [{ id: "s1", fields: ["name"] }]);
});

test("diffPlans of identical plans is empty", () => {
  const a = { items: [st("s1", 1, 1)] };
  const d = diffPlans(a, JSON.parse(JSON.stringify(a)));
  assert.deepEqual(d, { added: [], removed: [], moved: [], reordered: [], changed: [] });
});

test("diffPlans measures tow end points and hazard points", () => {
  const tow = { id: "t", kind: "tow", start: { lat: 0, lon: 0 }, end: { lat: 0, lon: 1 } };
  const towB = { ...tow, end: { lat: 0, lon: 2 } };
  const d = diffPlans({ items: [tow] }, { items: [towB] });
  assert.ok(Math.abs(d.moved[0].distance_nm - 60.04) < 0.01);
});

test("a hazard with a vertex added is reported as changed points", () => {
  const a = { items: [{ id: "h", kind: "hazard", name: "H", points: [{ lat: 0, lon: 0 }] }] };
  const b = { items: [{ id: "h", kind: "hazard", name: "H", points: [{ lat: 0, lon: 0 }, { lat: 1, lon: 1 }] }] };
  const d = diffPlans(a, b);
  assert.deepEqual(d.changed, [{ id: "h", fields: ["points"] }]);
  assert.deepEqual(d.moved, []);
});
