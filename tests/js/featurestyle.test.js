import { test } from "node:test";
import assert from "node:assert/strict";

import { FEATURE_DEFAULTS, featurePaint, withoutNulls } from "../../src/modcruise/web/static/featurestyle.js";

test("no style keeps the old look: light blue, 1.5 px, dashed", () => {
  const p = featurePaint();
  assert.deepEqual(p.line["line-dasharray"], [3, 2]);
  assert.deepEqual(p.line["line-color"], ["to-color", ["coalesce", ["get", "stroke"], "#7aa7d9"], "#7aa7d9"]);
  assert.deepEqual(p.line["line-width"], ["to-number", ["coalesce", ["get", "stroke-width"], 1.5], 1.5]);
  assert.equal(p.fill["fill-opacity"][2], 0.15);
  assert.deepEqual(FEATURE_DEFAULTS.dash, [3, 2]);
});

test("manifest style sets the layer values", () => {
  const p = featurePaint({ color: "#ff00ff", width: 3, dash: null, opacity: 0.5 });
  assert.equal(p.line["line-color"][2], "#ff00ff");
  assert.equal(p.line["line-width"][2], 3);
  assert.equal(p.line["line-opacity"][2], 0.5);
  assert.equal(p.line["line-dasharray"], null);
  assert.equal(p.points["circle-color"][2], "#ff00ff");
  assert.equal(p.points["circle-opacity"], 0.5);
  assert.equal(p.labels["text-color"][2], "#ff00ff");
  assert.equal(p.fill["fill-opacity"][2], 0.075);
});

test("per-feature properties are read first", () => {
  const p = featurePaint({ color: "#ff00ff" });
  assert.deepEqual(p.line["line-color"][1], ["coalesce", ["get", "stroke"], "#ff00ff"]);
  assert.deepEqual(p.fill["fill-color"][1], ["coalesce", ["get", "fill"], "#ff00ff"]);
  assert.deepEqual(p.points["circle-color"][1], ["coalesce", ["get", "marker-color"], "#ff00ff"]);
});

test("a custom dash pattern passes through", () => {
  assert.deepEqual(featurePaint({ dash: [4, 1] }).line["line-dasharray"], [4, 1]);
});

test("withoutNulls drops a solid line's null dash for addLayer", () => {
  const line = withoutNulls(featurePaint({ dash: null }).line);
  assert.equal("line-dasharray" in line, false);
  assert.ok("line-color" in line);
});
