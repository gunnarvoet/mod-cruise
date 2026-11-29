import test from "node:test";
import assert from "node:assert/strict";
import { fmtClock, fmtTime, insertAfterSelection, kindSummary, lineCollection, newItem, nextName, removeItems, reorder } from "../../src/modcruise/web/static/items.js";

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

test("lineCollection builds the line and its vertices with an end label", () => {
  const fc = lineCollection([[1, 2], [3, 4]], { lastLabel: "12.0 nm", props: { kind: "ignored" } });
  assert.equal(fc.features.length, 3);
  assert.deepEqual(fc.features[0].geometry, { type: "LineString", coordinates: [[2, 1], [4, 3]] });
  assert.deepEqual(fc.features[0].properties, {}); // no caller passes properties: the option is gone
  assert.deepEqual(fc.features[1].properties, {});
  assert.deepEqual(fc.features[2].properties, { label: "12.0 nm" });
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

test("kindSummary names the work of each kind", () => {
  const params = { ctd: { bottom_altitude_m: 10 }, micro: { profiles: 3 } };
  assert.equal(kindSummary({ kind: "port" }, params), "port");
  assert.equal(kindSummary({ kind: "port", arrive: "2027-03-05T08:00:00Z" }, params), `port, fixed ${fmtTime("2027-03-05T08:00:00Z")}`);
  assert.equal(kindSummary({ kind: "waypoint", pinned: true }, params), "waypoint, pinned");
  assert.equal(kindSummary({ kind: "station", work: [] }, params), "station");
  assert.equal(kindSummary({ kind: "station", depth: 1100, work: [{ kind: "ctd" }] }, params), "CTD 1090 m");
  assert.equal(kindSummary({ kind: "station", depth: 1100, work: [{ kind: "ctd", cast_depth: 500 }] }, params), "CTD 500 m");
  assert.equal(kindSummary({ kind: "station", work: [{ kind: "ctd" }] }, params), "CTD");
  assert.equal(kindSummary({ kind: "station", work: [{ kind: "micro" }, { kind: "custom", label: "net" }, { kind: "custom" }] }, params), "micro 3, custom: net, custom");
  assert.equal(kindSummary({ kind: "mooring", action: "recover" }, params), "mooring recover");
  assert.equal(kindSummary({ kind: "tow", tow_speed_kn: 4 }, params), "tow @ 4 kn");
  assert.equal(kindSummary({ kind: "tow" }, params), "tow");
  assert.equal(kindSummary({ kind: "tow", towed: false, tow_speed_kn: 7 }, params), "line @ 7 kn");
  assert.equal(kindSummary({ kind: "weather", hours: 12 }, params), "weather 12 h");
  assert.equal(kindSummary({ kind: "hazard", points: [{}, {}] }, params), "hazard (2 pt)");
});

test("newItem builds the fields the library requires per kind", () => {
  const base = newItem("waypoint", "W01", 32.5, -16.9);
  assert.equal(typeof base.id, "string");
  assert.deepEqual({ ...base, id: "x" }, { id: "x", name: "W01", kind: "waypoint", priority: "essential", daylight_only: false, extra_hours: 0, note: "", actual: { arrived: null, departed: null }, position: { lat: 32.5, lon: -16.9 } });
  assert.equal(newItem("port", "P", 0, 0).depart, null);
  assert.deepEqual(newItem("station", "S", 0, 0).work, [{ kind: "ctd", cast_depth: null, bottles: null, profiles: null, hours: null, label: "" }]);
  const m = newItem("mooring", "M1", 0, 0);
  assert.equal(m.action, "deploy");
  assert.equal(m.mooring_id, "M1");
  assert.deepEqual(newItem("tow", "T", 1, 2).end, { lat: 1, lon: 2.1 });
  assert.equal(newItem("weather", "WX", 0, 0).hours, 12);
  assert.deepEqual(newItem("hazard", "H", 1, 2).points, [{ lat: 1, lon: 2 }]);
  assert.throws(() => newItem("plane", "x", 0, 0), /unknown kind/);
});
