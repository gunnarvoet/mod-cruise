import { test } from "node:test";
import assert from "node:assert/strict";

import { syncFeatureLayers } from "../../src/modcruise/web/static/layersync.js";

const layer = (name, stamp) => ({ kind: "features", name, stamp });

test("a failed fetch leaves no stamp, so the next sync retries", async () => {
  const stamps = {};
  const calls = [];
  const errors = [];
  let fail = true;
  const fetchLayer = async (name) => {
    calls.push(name);
    if (fail) throw new Error("404");
    return { type: "FeatureCollection", features: [] };
  };
  const applied = [];
  const opts = { fetchLayer, apply: (l, fc) => applied.push(l.name), onError: (l, e) => errors.push(e.message) };
  await syncFeatureLayers([layer("cable", "s1")], stamps, opts);
  assert.deepEqual(stamps, {});
  assert.deepEqual(errors, ["404"]);
  fail = false;
  await syncFeatureLayers([layer("cable", "s1")], stamps, opts);
  assert.deepEqual(calls, ["cable", "cable"]);
  assert.deepEqual(stamps, { cable: "s1" });
  assert.deepEqual(applied, ["cable"]);
});

test("an unchanged stamp skips the fetch and a missing stamp never does", async () => {
  const stamps = { cable: "s1" };
  const calls = [];
  const opts = { fetchLayer: async (n) => (calls.push(n), {}), apply: () => {}, onError: () => {} };
  const names = await syncFeatureLayers(
    [layer("cable", "s1"), layer("eez", undefined), { kind: "grid", name: "bathy" }],
    stamps,
    opts,
  );
  assert.deepEqual(calls, ["eez"]);
  assert.deepEqual([...names], ["cable", "eez"]);
  await syncFeatureLayers([layer("eez", undefined)], stamps, opts);
  assert.deepEqual(calls, ["eez", "eez"]);
});
