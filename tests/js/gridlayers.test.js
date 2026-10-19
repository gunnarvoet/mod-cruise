import { test } from "node:test";
import assert from "node:assert/strict";

import { createGridLayers } from "../../src/modcruise/web/static/gridlayers.js";

const SST = {
  name: "sst", kind: "grid", status: "ready", title: "SST", unit: "degC", stamp: "a",
  stops: [[0, "#000"], [1, "#fff"]], vmin: 16, vmax: 22, opacity: 0.7, footprint: null,
  bounds: [-20.25, 29.75, -13.75, 36.25], dims: [{ name: "time", labels: ["d1", "d2", "d3"], default: 2 }],
  maxzoom: 8, interp: "linear",
};
const MB = { ...SST, name: "mb", title: "Multibeam", unit: "m", dims: [], stamp: "b" };

function fakeHandle() {
  const calls = [];
  return {
    calls,
    setGridLayer: (...a) => calls.push(["layer", ...a]),
    setGridSelection: (...a) => calls.push(["sel", ...a]),
    setLayerVisible: (...a) => calls.push(["vis", ...a]),
  };
}
function memStorage(init = {}) {
  const m = { ...init };
  return { getItem: (k) => m[k] ?? null, setItem: (k, v) => { m[k] = v; }, m };
}

test("apply draws new layers with defaults and skips unchanged stamps", () => {
  const h = fakeHandle();
  const g = createGridLayers({ handle: h });
  g.apply({ layers: [SST, MB, { name: "cable", kind: "features" }], folder: { ok: true } });
  assert.deepEqual(h.calls, [
    ["layer", "sst", SST], ["sel", "sst", "2"], ["vis", "grid-sst", true],
    ["layer", "mb", MB], ["sel", "mb", "0"], ["vis", "grid-mb", true],
  ]);
  h.calls.length = 0;
  g.apply({ layers: [SST, MB], folder: { ok: true } });
  assert.deepEqual(h.calls, []);
  g.apply({ layers: [{ ...SST, stamp: "a2" }], folder: { ok: true } });
  assert.deepEqual(h.calls, [
    ["layer", "sst", { ...SST, stamp: "a2" }], ["sel", "sst", "2"], ["vis", "grid-sst", true],
    ["layer", "mb", null],
  ]);
});

test("rows carry the three statuses", () => {
  const g = createGridLayers({ handle: fakeHandle() });
  g.apply({
    layers: [
      SST,
      { name: "p", kind: "grid", status: "preparing", title: "p" },
      { name: "e", kind: "grid", status: "error", title: "e", error: "no latitude" },
    ],
    folder: { ok: true },
  });
  const rows = g.rows();
  assert.deepEqual(rows.map((r) => [r.name, r.status]), [["sst", "ready"], ["p", "preparing"], ["e", "error"]]);
  assert.equal(rows[2].error, "no latitude");
  assert.deepEqual(rows[0].dims, [{ name: "time", label: "d3", k: 3, n: 3 }]);
  assert.equal(rows[0].on, true);
  assert.equal(g.folder().ok, true);
});

test("step wraps, toggle hides, and state is remembered", () => {
  const h = fakeHandle();
  const s = memStorage();
  const g = createGridLayers({ handle: h, storage: s });
  g.apply({ layers: [SST], folder: { ok: true } });
  g.step("sst", 0, 1);
  assert.equal(g.selText("sst"), "0");
  assert.deepEqual(h.calls.at(-1), ["sel", "sst", "0"]);
  g.step("sst", 0, -1);
  assert.equal(g.selText("sst"), "2");
  g.toggle("sst");
  assert.deepEqual(h.calls.at(-1), ["vis", "grid-sst", false]);
  assert.equal(g.visibleSel(), "");
  assert.deepEqual(JSON.parse(s.getItem("modcruise:grids")), { sst: { on: false, sel: [2] } });
  const g2 = createGridLayers({ handle: fakeHandle(), storage: memStorage({ "modcruise:grids": JSON.stringify({ sst: { on: true, sel: [1] } }) }) });
  g2.apply({ layers: [SST], folder: { ok: true } });
  assert.equal(g2.selText("sst"), "1");
  const g3 = createGridLayers({ handle: fakeHandle(), storage: memStorage({ "modcruise:grids": JSON.stringify({ sst: { on: true, sel: [9] } }) }) });
  g3.apply({ layers: [SST], folder: { ok: true } });
  assert.equal(g3.selText("sst"), "2");
});

test("visibleSel and readout", () => {
  const g = createGridLayers({ handle: fakeHandle() });
  g.apply({ layers: [SST, MB], folder: { ok: true } });
  assert.equal(g.visibleSel(), "sst:2,mb:0");
  assert.equal(g.readout({ sst: 18.4, mb: null }), "SST 18.4 degC · Multibeam –");
  assert.equal(g.formatValue(-1500.004), "-1500");
  assert.equal(g.formatValue(0.125), "0.13");
});
