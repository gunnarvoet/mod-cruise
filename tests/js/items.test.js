import test from "node:test";
import assert from "node:assert/strict";
import { fmtClock, insertAfterSelection, lineCollection, nextName, removeItems, reorder } from "../../src/modcruise/web/static/items.js";

const items = () => [{ id: "a" }, { id: "b" }, { id: "c" }];

test("removeItems drops the items and a dangling anchor", () => {
  const p = { items: items(), anchor: { item_id: "b", depart: "2027-03-01T00:00:00Z" } };
  removeItems(p, new Set(["b", "c"]));
  assert.deepEqual(p.items.map((i) => i.id), ["a"]);
  assert.equal(p.anchor, null);
});

test("removeItems keeps an anchor on a surviving item", () => {
  const p = { items: items(), anchor: { item_id: "a", depart: "2027-03-01T00:00:00Z" } };
  removeItems(p, ["c"]);
  assert.equal(p.anchor.item_id, "a");
});

test("reorder inserts before the target or at the end", () => {
  assert.deepEqual(reorder(items(), "c", "a").map((i) => i.id), ["c", "a", "b"]);
  assert.deepEqual(reorder(items(), "a", null).map((i) => i.id), ["b", "c", "a"]);
  const same = items();
  assert.equal(reorder(same, "a", "a"), same);
  assert.equal(reorder(same, "zz", "a"), same);
  assert.equal(reorder(same, "a", "zz"), same);
});

test("fmtClock takes the HH:MM of an ISO time", () => {
  assert.equal(fmtClock("2027-03-02T08:18:00Z"), "08:18");
  assert.equal(fmtClock(null), "");
});

test("lineCollection builds the line and its vertices with props and an end label", () => {
  const fc = lineCollection([[1, 2], [3, 4]], { props: { kind: "measure" }, lastLabel: "12.0 nm" });
  assert.equal(fc.features.length, 3);
  assert.deepEqual(fc.features[0].geometry, { type: "LineString", coordinates: [[2, 1], [4, 3]] });
  assert.deepEqual(fc.features[1].properties, { kind: "measure" });
  assert.deepEqual(fc.features[2].properties, { kind: "measure", label: "12.0 nm" });
  assert.equal(lineCollection([[1, 2]]).features.length, 1); // a single point has no line
});

test("insertAfterSelection inserts after the selected item or appends", () => {
  const p = { items: [{ id: "a" }, { id: "b" }, { id: "c" }] };
  insertAfterSelection(p, new Set(["a"]), [{ id: "x" }, { id: "y" }]);
  assert.deepEqual(p.items.map((i) => i.id), ["a", "x", "y", "b", "c"]);
  insertAfterSelection(p, new Set(), [{ id: "z" }]);
  assert.equal(p.items.at(-1).id, "z");
  insertAfterSelection(p, new Set(["missing"]), [{ id: "w" }]);
  assert.equal(p.items.at(-1).id, "w");
  insertAfterSelection(p, new Set(["missing", "a"]), [{ id: "v" }]);
  assert.equal(p.items.at(-1).id, "v"); // the first selected id decides, as today
});

test("nextName escapes a prefix with regex metacharacters", () => {
  const plan = { items: [{ name: "S(01" }, { name: "S(07" }, { name: "SX03" }] };
  assert.equal(nextName(plan, "S("), "S(08");
  assert.equal(nextName(plan, "S"), "S01");
});
