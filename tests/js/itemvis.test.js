import { test } from "node:test";
import assert from "node:assert/strict";

import { ITEM_TOGGLES, itemLayerVisibility } from "../../src/modcruise/web/static/itemvis.js";

const ALL = ["points", "lines", "line-ends", "route", "labels", "line-labels"];

test("all on shows every plan layer", () => {
  const v = itemLayerVisibility({});
  assert.deepEqual(Object.keys(v).sort(), [...ALL].sort());
  for (const id of ALL) assert.equal(v[id], true);
});

test("plan off hides markers, lines, route and labels", () => {
  const v = itemLayerVisibility({ plan: false });
  for (const id of ALL) assert.equal(v[id], false);
});

test("plan on again keeps route and labels off when their own toggles are off", () => {
  const v = itemLayerVisibility({ plan: true, route: false, labels: false });
  assert.equal(v.points, true);
  assert.equal(v.lines, true);
  assert.equal(v["line-ends"], true);
  assert.equal(v.route, false);
  assert.equal(v.labels, false);
  assert.equal(v["line-labels"], false);
});

test("route and labels toggles alone leave the markers on", () => {
  const v = itemLayerVisibility({ route: false });
  assert.equal(v.route, false);
  assert.equal(v.points, true);
  assert.equal(v.labels, true);
});

test("the toggle names", () => {
  assert.deepEqual([...ITEM_TOGGLES].sort(), ["labels", "plan", "route"]);
});
