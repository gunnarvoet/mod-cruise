import { test } from "node:test";
import assert from "node:assert/strict";

import { buildSegments, createTrackLayers, percentile, renderTrackRows, typingIn, ageText, TRACK_STALE_S } from "../../src/modcruise/web/static/tracklayers.js";
import { createGridLayers, formatValue } from "../../src/modcruise/web/static/gridlayers.js";

const H = 3600;
const T0 = Date.UTC(2026, 9, 21) / 1000; // 2026-10-21 00:00 UTC
const CM = {
  viridis: [[0, "#440154"], [1, "#fde725"]],
  plasma: [[0, "#0d0887"], [1, "#f0f921"]],
  RdYlBu_r: [[0, "#313695"], [1, "#a50026"]],
};
const SST = { name: "sst", title: "SST", unit: "degC", stops: CM.RdYlBu_r, vmin: 0, vmax: 47, fixed: false };
const SSS = { name: "sss", title: "Salinity", unit: "", stops: CM.viridis, vmin: 30, vmax: 40, fixed: true };
const UW = {
  name: "uw", kind: "track", status: "ready", error: null, title: "Underway", stamp: "s1",
  time_range: ["2026-10-21T00:00:00Z", "2026-10-22T23:00:00Z"], n: 48, gap_s: 4000,
  default_var: "sst", vars: [SST, SSS], cmaps: CM,
};
// hourly points for 48 h, sst equal to the hour index, so percentiles are easy to read
const K = Array.from({ length: 48 }, (_, k) => k);
const DATA = {
  t: K.map((k) => T0 + k * H),
  lat: K.map((k) => 30 + k * 0.01),
  lon: K.map((k) => -20 + k * 0.01),
  vars: { sst: K.map((k) => k), sss: K.map(() => 35) },
};

function fakeHandle() {
  const calls = [];
  return {
    calls,
    setTrackLayer: (...a) => calls.push(["layer", ...a]),
    setTrackStyle: (...a) => calls.push(["style", ...a]),
    moveTrackLayer: (...a) => calls.push(["move", ...a]),
    setLayerVisible: (...a) => calls.push(["vis", ...a]),
  };
}
function memStorage(init = {}) {
  const m = { ...init };
  return { getItem: (k) => m[k] ?? null, setItem: (k, v) => { m[k] = v; }, m };
}
function fetcher(data = DATA) {
  const f = (name, stamp) => {
    f.calls.push([name, stamp]);
    return Promise.resolve(typeof data === "function" ? data(name, stamp) : data);
  };
  f.calls = [];
  return f;
}
const listing = (...layers) => ({ layers, folder: { ok: true } });
const lastStyle = (h, name = "uw") => h.calls.filter((c) => c[0] === "style" && c[1] === name).at(-1)?.[2];
const range = (h) => [lastStyle(h).vmin, lastStyle(h).vmax];

async function setup({ now = () => null, storage = null, data = DATA } = {}) {
  const h = fakeHandle();
  const fetchData = fetcher(data);
  const tl = createTrackLayers({ handle: h, storage, fetchData, now });
  await tl.apply(listing(UW));
  return { h, tl, fetchData };
}

test("percentile skips nulls and a spike stays outside the 98th", () => {
  const v = [null, 3, 1, NaN, 2, 4, 100, null];
  assert.equal(percentile(v, 0.02), 1);
  assert.equal(percentile(v, 0.98), 4); // floor(0.98 * 4) = 3, the 4th of 1 2 3 4 100
  assert.equal(percentile([null, null], 0.5), null);
  assert.equal(percentile([], 0.5), null);
});

test("buildSegments breaks at a gap longer than gapS and at a null", () => {
  const d = {
    t: [0, 60, 120, 720, 780, 840, 900],
    lat: [0, 1, 2, 3, 4, 5, 6],
    lon: [10, 11, 12, 13, 14, 15, 16],
    vars: { x: [1, 2, 3, 4, 5, null, 7] },
  };
  const fc = buildSegments(d, "x", 300);
  assert.equal(fc.type, "FeatureCollection");
  assert.deepEqual(
    fc.features.map((f) => [f.geometry.type, f.geometry.coordinates, f.properties]),
    [
      ["LineString", [[10, 0], [11, 1]], { t: 60, v: 2 }],
      ["LineString", [[11, 1], [12, 2]], { t: 120, v: 3 }],
      ["LineString", [[13, 3], [14, 4]], { t: 780, v: 5 }],
    ],
  );
  assert.deepEqual(buildSegments(d, "missing", 300).features, []);
});

test("apply fetches, draws, and styles a new track with the defaults", async () => {
  const { h, fetchData } = await setup();
  assert.deepEqual(fetchData.calls, [["uw", "s1"]]);
  assert.deepEqual(h.calls.map((c) => c.slice(0, 2)), [["vis", "track-uw"], ["layer", "uw"], ["style", "uw"]]);
  assert.deepEqual(h.calls[0], ["vis", "track-uw", true]);
  assert.equal(h.calls[1][2].features.length, 47);
  assert.deepEqual(h.calls[1][3], { before: null });
  // shown over all points: indices floor(0.02 * 47) = 0 and floor(0.98 * 47) = 46
  assert.deepEqual(lastStyle(h), { stops: CM.RdYlBu_r, vmin: 0, vmax: 46, t0: null, t1: null });
});

test("the show windows and near ship take their percentiles over the drawn points", async () => {
  const { h, tl } = await setup();
  tl.setWindow("uw", "24");
  assert.deepEqual(range(h), [23, 46]);
  assert.equal(lastStyle(h).t0, T0 + 23 * H);
  tl.setWindow("uw", "6");
  assert.deepEqual(range(h), [41, 46]);
  tl.setWindow("uw", "all");
  tl.setMode("uw", "near");
  assert.deepEqual(range(h), [44, 46]); // hours 44 to 47
  tl.setNearHours("uw", 10);
  assert.deepEqual(range(h), [37, 46]); // hours 37 to 47, floor(0.98 * 10) = 9
  const r = tl.rows()[0];
  assert.equal(r.mode, "near");
  assert.equal(r.nearH, 10);
  assert.equal(r.modeLabel, "near ship 10 h");
});

test("the page clock clips the drawn points, and near ends at the newest drawn point", async () => {
  let now = T0 + 30.5 * H;
  const { h, tl } = await setup({ now: () => now });
  // hours 0 to 30 drawn: floor(0.98 * 30) = 29
  assert.deepEqual(range(h), [0, 29]);
  assert.equal(lastStyle(h).t1, now);
  tl.setMode("uw", "near");
  // hours 27 to 30, ending at hour 30, not at the clock's 30.5
  assert.deepEqual(range(h), [27, 29]);
  tl.setMode("uw", "shown");
  tl.setWindow("uw", "24");
  assert.equal(lastStyle(h).t0, now - 24 * H);
  now = T0 + 100 * H; // past the record: the end is the last point
  tl.tick();
  assert.deepEqual(range(h), [23, 46]);
  assert.equal(lastStyle(h).t1, now);
  assert.equal(lastStyle(h).t0, T0 + 23 * H);
});

test("fixed starts from the current range and holds it", async () => {
  let now = T0 + 30.5 * H;
  const { h, tl } = await setup({ now: () => now });
  tl.setMode("uw", "near");
  tl.setMode("uw", "fixed");
  assert.deepEqual(range(h), [27, 29]);
  let r = tl.rows()[0];
  assert.deepEqual([r.mode, r.vmin, r.vmax, r.modeLabel], ["fixed", 27, 29, "fixed"]);
  now = T0 + 47 * H;
  tl.tick();
  assert.deepEqual(range(h), [27, 29]);
  tl.setFixed("uw", 10, 12.5);
  assert.deepEqual(range(h), [10, 12.5]);
  tl.setFixed("uw", 14, 11); // reversed ends are swapped
  assert.deepEqual(range(h), [11, 14]);
  tl.setFixed("uw", NaN, 3); // ignored
  assert.deepEqual(range(h), [11, 14]);
});

test("a sidecar range makes fixed the default for that variable", async () => {
  const { h, tl } = await setup();
  tl.setVar("uw", "sss");
  const r = tl.rows()[0];
  assert.deepEqual([r.var, r.mode, r.vmin, r.vmax, r.unit, r.cmap], ["sss", "fixed", 30, 40, "", "viridis"]);
  assert.deepEqual(range(h), [30, 40]);
  // the var change redraws the segments with the new variable's values
  const layer = h.calls.filter((c) => c[0] === "layer").at(-1);
  assert.equal(layer[2].features[0].properties.v, 35);
});

test("equal ends widen and a window without values falls back to the listing", async () => {
  const flat = { ...DATA, vars: { sst: K.map((k) => (k < 40 ? 5 : null)), sss: DATA.vars.sss } };
  const { h, tl } = await setup({ data: flat });
  const [lo, hi] = range(h);
  assert.ok(lo < 5 && hi > 5 && hi - lo < 0.1, `${lo} ${hi}`);
  tl.setWindow("uw", "6"); // hours 41 to 47 are all null
  assert.deepEqual(range(h), [0, 47]);
  assert.equal(tl.rows()[0].modeLabel, "last 6 h");
  tl.setVar("uw", "sss");
  tl.setMode("uw", "shown");
  const [lo2, hi2] = range(h);
  assert.ok(lo2 < 35 && hi2 > 35, `${lo2} ${hi2}`);
});

test("the colormap defaults to the listing's stops and switches by name", async () => {
  const { h, tl } = await setup();
  let r = tl.rows()[0];
  assert.equal(r.cmap, "RdYlBu_r");
  assert.deepEqual(r.cmaps, ["viridis", "plasma", "RdYlBu_r"]);
  assert.deepEqual(r.stops, CM.RdYlBu_r);
  tl.setCmap("uw", "plasma");
  assert.deepEqual(lastStyle(h).stops, CM.plasma);
  tl.setCmap("uw", "jet"); // not offered: ignored
  assert.equal(tl.rows()[0].cmap, "plasma");
  // the colormap is per variable
  tl.setVar("uw", "sss");
  assert.equal(tl.rows()[0].cmap, "viridis");
  tl.setVar("uw", "sst");
  assert.equal(tl.rows()[0].cmap, "plasma");
});

test("the state round trips through storage", async () => {
  const s = memStorage();
  const a = await setup({ storage: s });
  a.tl.toggle("uw");
  a.tl.setWindow("uw", "24");
  a.tl.setMode("uw", "near");
  a.tl.setNearHours("uw", 5);
  a.tl.setCmap("uw", "plasma");
  a.tl.setVar("uw", "sss");
  assert.deepEqual(a.h.calls.filter((c) => c[0] === "vis").at(-1), ["vis", "track-uw", false]);
  const b = await setup({ storage: s });
  assert.deepEqual(b.h.calls[0], ["vis", "track-uw", false]);
  const r = b.tl.rows()[0];
  assert.deepEqual([r.on, r.var, r.window], [false, "sss", "24"]);
  b.tl.setVar("uw", "sst");
  const r2 = b.tl.rows()[0];
  assert.deepEqual([r2.mode, r2.nearH, r2.cmap], ["near", 5, "plasma"]);
  assert.ok(JSON.parse(s.m["modcruise:tracks"]).uw);
});

test("a stored garbage state is ignored", async () => {
  for (const raw of ["null", "[1]", "oops", JSON.stringify({ uw: { on: "x", var: 3, window: "12", vars: { sst: { mode: "odd", nearH: -1, cmap: "jet" } } } })]) {
    const { tl } = await setup({ storage: memStorage({ "modcruise:tracks": raw }) });
    const r = tl.rows()[0];
    assert.deepEqual([r.on, r.var, r.window, r.mode, r.nearH, r.cmap], [true, "sst", "all", "shown", 3, "RdYlBu_r"]);
  }
});

test("storage that throws leaves the choices for this page", async () => {
  const bad = { getItem: () => { throw new Error("denied"); }, setItem: () => { throw new Error("denied"); } };
  const { h, tl } = await setup({ storage: bad });
  tl.setWindow("uw", "6");
  assert.deepEqual(range(h), [41, 46]);
  assert.equal(tl.rows()[0].window, "6");
});

test("a new stamp refetches once and keeps the mode, variable, and fixed range", async () => {
  const s = memStorage();
  const { h, tl, fetchData } = await setup({ storage: s });
  tl.setMode("uw", "fixed");
  tl.setFixed("uw", 3, 9);
  h.calls.length = 0;
  await tl.apply(listing(UW));
  assert.deepEqual(h.calls, []);
  assert.equal(fetchData.calls.length, 1);
  await tl.apply(listing({ ...UW, stamp: "s2" }));
  assert.deepEqual(fetchData.calls, [["uw", "s1"], ["uw", "s2"]]);
  assert.deepEqual(range(h), [3, 9]);
  const r = tl.rows()[0];
  assert.deepEqual([r.var, r.mode], ["sst", "fixed"]);
});

test("a stale fetch that resolves after a newer stamp is dropped", async () => {
  const h = fakeHandle();
  const resolvers = {};
  const fetchData = (name, stamp) => new Promise((res) => { resolvers[stamp] = res; });
  const tl = createTrackLayers({ handle: h, fetchData });
  const p1 = tl.apply(listing(UW));
  const p2 = tl.apply(listing({ ...UW, stamp: "s2" }));
  resolvers.s2({ ...DATA, vars: { sst: K.map(() => 1), sss: DATA.vars.sss } });
  await p2;
  resolvers.s1(DATA);
  await p1;
  const layers = h.calls.filter((c) => c[0] === "layer");
  assert.equal(layers.length, 1);
  assert.equal(layers[0][2].features[0].properties.v, 1);
});

test("a remembered variable that left the file falls back to default_var", async () => {
  const s = memStorage();
  const a = await setup({ storage: s });
  a.tl.setVar("uw", "sss");
  const rewritten = { ...UW, stamp: "s2", vars: [SST], cmaps: { RdYlBu_r: CM.RdYlBu_r } };
  await a.tl.apply(listing(rewritten));
  const r = a.tl.rows()[0];
  assert.equal(r.var, "sst");
  assert.deepEqual(r.vars, [{ name: "sst", title: "SST" }]);
});

test("move swaps neighbors and moves the drawn layer", async () => {
  const h = fakeHandle();
  const s = memStorage();
  const tl = createTrackLayers({ handle: h, storage: s, fetchData: fetcher() });
  const B = { ...UW, name: "b", title: "B" };
  // nothing remembered: the last listed is on top, as for grids
  await tl.apply(listing(UW, B, { name: "g", kind: "grid", status: "ready" }));
  assert.deepEqual(tl.rows().map((r) => [r.name, r.first, r.last]), [["b", true, false], ["uw", false, true]]);
  h.calls.length = 0;
  tl.move("uw", -1); // to the top: above every other track
  assert.deepEqual(h.calls, [["move", "uw", { before: null }]]);
  assert.deepEqual(tl.rows().map((r) => r.name), ["uw", "b"]);
  assert.deepEqual(JSON.parse(s.m["modcruise:tracks:order"]), ["uw", "b"]);
  h.calls.length = 0;
  tl.move("uw", -1); // already on top
  assert.deepEqual(h.calls, []);
  tl.move("b", 1);
  assert.deepEqual(h.calls, []); // already at the bottom
  tl.move("uw", 1);
  assert.deepEqual(h.calls, [["move", "uw", { before: "b" }]]); // below b: under the one above
  assert.deepEqual(tl.rows().map((r) => r.name), ["b", "uw"]);
});

test("a layer that leaves or turns to error is removed, non-ready rows show", async () => {
  const { h, tl } = await setup();
  h.calls.length = 0;
  await tl.apply(listing({ name: "uw", kind: "track", status: "error", error: "bad file", title: "Underway" }));
  assert.deepEqual(h.calls, [["layer", "uw", null]]);
  const r = tl.rows()[0];
  assert.deepEqual([r.kind, r.status, r.error, r.on], ["track", "error", "bad file", false]);
  h.calls.length = 0;
  await tl.apply(listing());
  assert.deepEqual(h.calls, []);
  assert.deepEqual(tl.rows(), []);
});

// A fetcher that fails while `fail.on` is set.
function flaky(fail) {
  const f = (name, stamp) => {
    f.calls.push([name, stamp]);
    return fail.on ? Promise.reject(new Error("net")) : Promise.resolve(DATA);
  };
  f.calls = [];
  return f;
}

for (const [how, next] of [
  ["leaves", listing()],
  ["turns to error", listing({ name: "uw", kind: "track", status: "error", error: "bad file", title: "Underway" })],
]) {
  test(`a drawn layer whose refetch failed is removed when it ${how}`, async () => {
    const fail = { on: false };
    const h = fakeHandle();
    const tl = createTrackLayers({ handle: h, fetchData: flaky(fail) });
    await tl.apply(listing(UW)); // drawn at s1
    fail.on = true;
    await tl.apply(listing({ ...UW, stamp: "s2" })); // the refetch fails
    assert.match(tl.rows()[0].error, /track data not loaded: net/);
    h.calls.length = 0;
    await tl.apply(next);
    assert.deepEqual(h.calls, [["layer", "uw", null]]);
  });
}

test("a failed fetch is retried on the next tick", async () => {
  const fail = { on: true };
  const h = fakeHandle();
  const fetchData = flaky(fail);
  const tl = createTrackLayers({ handle: h, fetchData });
  await tl.apply(listing(UW));
  assert.match(tl.rows()[0].error, /not loaded/);
  await tl.tick(); // still failing: retried, the error stays
  assert.deepEqual(fetchData.calls, [["uw", "s1"], ["uw", "s1"]]);
  assert.match(tl.rows()[0].error, /not loaded/);
  fail.on = false;
  await tl.tick();
  assert.equal(fetchData.calls.length, 3);
  assert.equal(tl.rows()[0].error, null);
  assert.equal(h.calls.filter((c) => c[0] === "layer" && c[2] !== null).length, 1);
  await tl.tick(); // loaded: no more fetches
  assert.equal(fetchData.calls.length, 3);
});

test("toggle on restyles for the current clock", async () => {
  let now = T0 + 10 * H;
  const { h, tl } = await setup({ now: () => now });
  tl.toggle("uw");
  now = T0 + 20 * H;
  tl.tick(); // an off layer is not restyled
  assert.equal(lastStyle(h).t1, T0 + 10 * H);
  h.calls.length = 0;
  tl.toggle("uw");
  assert.deepEqual(h.calls.map((c) => c[0]), ["style", "vis"]);
  assert.equal(lastStyle(h).t1, now);
});

test("readout names the layer, variable, value, and time", async () => {
  const { tl } = await setup();
  const f = { layer: { id: "track-uw" }, properties: { t: T0 + 13 * H + 7 * 60, v: 18.4567 } };
  // span 46: one decimal
  assert.equal(tl.readout(f), "Underway SST 18.5 degC, 13:07 UTC");
  tl.setVar("uw", "sss");
  assert.equal(tl.readout({ source: "track-uw", properties: { t: T0, v: 35.123 } }), "Underway Salinity 35.1, 00:00 UTC");
  assert.equal(tl.readout({ layer: { id: "track-nope" }, properties: { t: T0, v: 1 } }), "");
});

test("formatValue is exported from gridlayers and still on the grid object", () => {
  assert.equal(formatValue(18.4, 6), "18.4");
  assert.equal(createGridLayers({ handle: {} }).formatValue(0.0123, 0.05), "0.0123");
});

test("a rewrite that drops the chosen variable redraws the loaded data at once", async () => {
  const s = memStorage();
  const h = fakeHandle();
  let release;
  const fetchData = (name, stamp) => (stamp === "s1" ? Promise.resolve(DATA) : new Promise((res) => { release = res; }));
  const tl = createTrackLayers({ handle: h, storage: s, fetchData });
  await tl.apply(listing(UW));
  tl.setVar("uw", "sss");
  h.calls.length = 0;
  const p = tl.apply(listing({ ...UW, stamp: "s2", vars: [SST] }));
  // the s1 data still holds sst: its segments replace the sss ones before s2 lands
  const layer = h.calls.find((c) => c[0] === "layer");
  assert.ok(layer, "redrawn at once");
  assert.equal(layer[2].features[0].properties.v, 1);
  assert.deepEqual(range(h), [0, 46]);
  release(DATA);
  await p;
});

test("old segments are not styled with a variable they do not hold", async () => {
  const h = fakeHandle();
  let release;
  const ONLY = { ...UW, default_var: "sss", vars: [{ ...SSS, fixed: false }] };
  const old = { ...DATA, vars: { sss: K.map((k) => 30 + k / 10) } };
  const fetchData = (name, stamp) => (stamp === "s1" ? Promise.resolve(old) : new Promise((res) => { release = res; }));
  const tl = createTrackLayers({ handle: h, fetchData, now: () => T0 + 100 * H });
  await tl.apply(listing(ONLY));
  h.calls.length = 0;
  const p = tl.apply(listing({ ...UW, stamp: "s2", vars: [SST] }));
  tl.tick();
  tl.setWindow("uw", "24");
  assert.deepEqual(h.calls, [], "no redraw and no restyle of the sss segments");
  release(DATA);
  await p;
  const layer = h.calls.find((c) => c[0] === "layer");
  assert.equal(layer[2].features[0].properties.v, 1);
  assert.deepEqual(range(h), [23, 46]);
});

test("a stored colormap that names an inherited key is repaired", async () => {
  for (const cmap of ["toString", "constructor", "__proto__"]) {
    const raw = JSON.stringify({ uw: { vars: { sst: { cmap } } } });
    const { h, tl } = await setup({ storage: memStorage({ "modcruise:tracks": raw }) });
    assert.equal(tl.rows()[0].cmap, "RdYlBu_r", cmap);
    assert.deepEqual(lastStyle(h).stops, CM.RdYlBu_r);
    tl.setCmap("uw", cmap); // not offered: ignored
    assert.equal(tl.rows()[0].cmap, "RdYlBu_r", cmap);
  }
});

test("hover readouts reuse the computed range and never sort", async () => {
  let now = T0 + 30.5 * H;
  const { h, tl } = await setup({ now: () => now });
  const f = { layer: { id: "track-uw" }, properties: { t: T0 + 13 * H, v: 18.4567 } };
  const sort = Array.prototype.sort;
  let sorts = 0;
  Array.prototype.sort = function (...a) {
    sorts += 1;
    return sort.apply(this, a);
  };
  try {
    for (let i = 0; i < 20; i++) {
      now += 60; // the replay clock moves, but no new point is reached
      tl.readout(f);
      tl.rows();
    }
    assert.equal(sorts, 0);
    now = T0 + 31.2 * H; // one more point drawn: the range is computed once
    tl.tick();
    tl.readout(f);
    assert.equal(sorts, 2); // the 2nd and the 98th percentile
  } finally {
    Array.prototype.sort = sort;
  }
  assert.deepEqual(range(h), [0, 30]);
});

test("between ticks the rows and the readout use the clock of the last tick", async () => {
  let now = T0 + 30.5 * H;
  const { h, tl } = await setup({ now: () => now });
  tl.setMode("uw", "near");
  now = T0 + 40.5 * H; // the clock moved, no tick yet: the map still shows hour 30
  assert.deepEqual([tl.rows()[0].vmin, tl.rows()[0].vmax], range(h));
  tl.setWindow("uw", "24"); // a change between ticks keeps the clip of the last tick
  assert.equal(lastStyle(h).t1, T0 + 30.5 * H);
  tl.tick();
  assert.equal(lastStyle(h).t1, now);
  assert.deepEqual([tl.rows()[0].vmin, tl.rows()[0].vmax], range(h));
});

test("new data between ticks is drawn with the clip of the last tick", async () => {
  let now = T0 + 30.5 * H;
  const h = fakeHandle();
  const tl = createTrackLayers({ handle: h, fetchData: fetcher(), now: () => now });
  tl.tick();
  now = T0 + 40.5 * H;
  await tl.apply(listing(UW));
  assert.equal(lastStyle(h).t1, T0 + 30.5 * H);
  assert.deepEqual([tl.rows()[0].vmin, tl.rows()[0].vmax], range(h));
});

// A document just big enough for renderTrackRows: elements keep their children and
// listeners, and `fire` calls the listeners of one event type.
function fakeDoc() {
  const listeners = (n) => {
    n.on = {};
    n.addEventListener = (type, fn, opts) => {
      (n.on[type] ??= []).push({ fn, once: opts?.once });
    };
    n.fire = (type, ev = {}) => {
      const ls = n.on[type] ?? [];
      n.on[type] = ls.filter((l) => !l.once);
      for (const l of ls) l.fn(ev);
    };
    return n;
  };
  const doc = listeners({});
  doc.createElement = (tag) =>
    listeners({
      tag,
      children: [],
      dataset: {},
      style: {},
      append(...c) {
        this.children.push(...c);
      },
      replaceChildren(...c) {
        this.children = c;
      },
    });
  return doc;
}
const descendants = (n) => (n.children ?? []).flatMap((c) => [c, ...descendants(c)]);
const inputs = (box) => descendants(box).filter((n) => n.tag === "input" && n.type === "number");
const tick0 = () => new Promise((r) => setTimeout(r, 0));

test("committing one fixed bound keeps the other bound exact", async () => {
  const { tl } = await setup();
  const doc = fakeDoc();
  const box = doc.createElement("div");
  tl.setMode("uw", "fixed");
  tl.setFixed("uw", 10.123456, 30.987654);
  renderTrackRows(doc, box, tl);
  const [lo, hi] = inputs(box);
  assert.notEqual(hi.value, "30.987654"); // the input shows a rounded max
  lo.value = "12";
  lo.fire("input");
  lo.fire("keydown", { key: "Enter" });
  assert.deepEqual([tl.rows()[0].vmin, tl.rows()[0].vmax], [12, 30.987654]);
  hi.value = "29";
  hi.fire("input");
  hi.fire("change");
  assert.deepEqual([tl.rows()[0].vmin, tl.rows()[0].vmax], [12, 29]);
});

test("a track input that loses focus redraws the rows after the focus settles", async () => {
  const { tl } = await setup();
  const doc = fakeDoc();
  const box = doc.createElement("div");
  tl.setMode("uw", "near");
  let redraws = 0;
  renderTrackRows(doc, box, tl, { onChange: () => (redraws += 1) });
  const [h] = inputs(box);
  h.fire("blur");
  assert.equal(redraws, 0); // not inside the blur, the focus has not moved yet
  await tick0();
  assert.equal(redraws, 1);
});

test("a blur from a pressed pointer redraws only after the pointer is released", async () => {
  const { tl } = await setup();
  const doc = fakeDoc();
  const box = doc.createElement("div");
  tl.setMode("uw", "near");
  let redraws = 0;
  renderTrackRows(doc, box, tl, { onChange: () => (redraws += 1) });
  const [h] = inputs(box);
  doc.fire("pointerdown");
  h.fire("blur");
  await tick0();
  assert.equal(redraws, 0); // a redraw now would take the button the click lands on
  doc.fire("pointerup");
  assert.equal(redraws, 0);
  await tick0();
  assert.equal(redraws, 1);
});

test("typingIn holds a redraw only for a number input inside the rows", () => {
  const box = { contains: (n) => n?.inside === true };
  assert.equal(typingIn(box, { inside: true, tagName: "INPUT", type: "number" }), true);
  // a checked or unchecked box keeps focus after the click; the redraw must still run
  assert.equal(typingIn(box, { inside: true, tagName: "INPUT", type: "checkbox" }), false);
  assert.equal(typingIn(box, { inside: true, tagName: "SELECT" }), false);
  assert.equal(typingIn(box, { inside: false, tagName: "INPUT", type: "number" }), false);
  assert.equal(typingIn(box, null), false);
});

test("ageText reads minutes, hours, and days", () => {
  assert.equal(ageText(20), "<1 min");
  assert.equal(ageText(14 * 60 + 30), "14 min");
  assert.equal(ageText(2 * H + 5 * 60), "2 h 05 min");
  assert.equal(ageText(3 * 24 * H + 600), "3 d");
});

test("a row gives the age of the newest drawn point, stale past TRACK_STALE_S", async () => {
  // the last point is at hour 47; the clock 10 min later is fresh, 20 min later is stale
  let now = T0 + 47 * H + 600;
  const { tl } = await setup({ now: () => now });
  let r = tl.rows()[0];
  assert.equal(r.age, 600);
  assert.equal(r.lastTime, "23:00");
  assert.equal(r.stale, false);
  now = T0 + 47 * H + TRACK_STALE_S + 60;
  await tl.tick();
  r = tl.rows()[0];
  assert.equal(r.age, TRACK_STALE_S + 60);
  assert.equal(r.stale, true);
});

test("in a replay the age counts from the newest point at or before the clock", async () => {
  // the file runs ahead of the clock: the newest drawn point is at hour 10
  const { tl } = await setup({ now: () => T0 + 10 * H + 120 });
  const r = tl.rows()[0];
  assert.equal(r.age, 120);
  assert.equal(r.lastTime, "10:00");
});

test("without a page clock or before the data arrives there is no age", async () => {
  const { tl } = await setup({ now: () => null });
  assert.equal(tl.rows()[0].age, null);
  assert.equal(tl.rows()[0].stale, false);
  const h = fakeHandle();
  const pending = createTrackLayers({ handle: h, fetchData: () => new Promise(() => {}), now: () => T0 });
  pending.apply(listing(UW));
  assert.equal(pending.rows()[0].age, null);
});
