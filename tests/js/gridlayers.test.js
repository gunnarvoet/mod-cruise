import { test } from "node:test";
import assert from "node:assert/strict";

import { createGridLayers, throttled } from "../../src/modcruise/web/static/gridlayers.js";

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
  // visibility is recorded before the layer exists, so a remembered-off layer is
  // added hidden and never requests a burst of tiles
  assert.deepEqual(h.calls, [
    ["vis", "grid-sst", true], ["layer", "sst", SST, { before: null }], ["sel", "sst", "2"],
    ["vis", "grid-mb", true], ["layer", "mb", MB, { before: null }], ["sel", "mb", "0"],
  ]);
  h.calls.length = 0;
  g.apply({ layers: [SST, MB], folder: { ok: true } });
  assert.deepEqual(h.calls, []);
  // a refreshed stamp goes back below the next grid in list order
  g.apply({ layers: [{ ...SST, stamp: "a2" }, MB], folder: { ok: true } });
  assert.deepEqual(h.calls, [
    ["vis", "grid-sst", true], ["layer", "sst", { ...SST, stamp: "a2" }, { before: "mb" }], ["sel", "sst", "2"],
  ]);
  h.calls.length = 0;
  g.apply({ layers: [{ ...SST, stamp: "a2" }], folder: { ok: true } });
  assert.deepEqual(h.calls, [["layer", "mb", null]]);
});

test("a remembered-off layer is hidden before it is added", () => {
  const h = fakeHandle();
  const s = memStorage({ "modcruise:grids": JSON.stringify({ sst: { on: false, sel: [2] } }) });
  const g = createGridLayers({ handle: h, storage: s });
  g.apply({ layers: [SST], folder: { ok: true } });
  assert.deepEqual(h.calls[0], ["vis", "grid-sst", false]);
});

test("a stored null or array state is ignored", () => {
  for (const raw of ["null", "[1]", "oops"]) {
    const g = createGridLayers({ handle: fakeHandle(), storage: memStorage({ "modcruise:grids": raw }) });
    g.apply({ layers: [SST], folder: { ok: true } });
    assert.equal(g.selText("sst"), "2");
  }
});

test("formatValue picks its precision from the layer's span", () => {
  const g = createGridLayers({ handle: fakeHandle() });
  assert.equal(g.formatValue(0.0123, 0.05), "0.0123");
  assert.equal(g.formatValue(18.4, 6), "18.4");
  assert.equal(g.formatValue(1234.5, 3000), "1235");
  assert.equal(g.formatValue(-1500.004), "-1500");
  g.apply({ layers: [{ ...MB, title: "SSH", unit: "m", vmin: -0.2, vmax: 0.3 }], folder: { ok: true } });
  assert.equal(g.readout({ mb: 0.0123 }), "SSH 0.012 m");
  assert.equal(g.rows()[0].ticks, undefined);
});

test("throttled calls lead and trail with the last arguments", () => {
  let t = 0;
  const calls = [];
  const timers = [];
  const f = throttled((x) => calls.push(x), 200, { now: () => t, schedule: (cb, ms) => timers.push([cb, ms]) });
  f(1);
  assert.deepEqual(calls, [1]);
  t = 50;
  f(2);
  f(3);
  assert.deepEqual(calls, [1]);
  assert.equal(timers.length, 1);
  assert.equal(timers[0][1], 150);
  t = 200;
  timers[0][0]();
  assert.deepEqual(calls, [1, 3]);
  t = 250;
  f(4);
  f.cancel();
  assert.equal(timers.length, 2);
  timers[1][0]();
  assert.deepEqual(calls, [1, 3]);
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
