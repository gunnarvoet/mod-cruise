import { test } from "node:test";
import assert from "node:assert/strict";

import { ageLine, createLiveState, createTrackBuffer, isTypingIn, leavingFirstPort, shouldDeferRender } from "../../src/modcruise/web/static/live.js";

const REC = { time: "2025-10-26T14:32:07Z", lat: 32, lon: -16, sog_kn: 9.8, cog: 284.5, heading: 285, depth_m: null, source: "underway:x.gps" };

test("age and stale follow the server clock", () => {
  let wall = 1_000_000;
  const live = createLiveState({ staleAfterS: 60, wall: () => wall });
  assert.equal(live.ageS(), null);
  assert.equal(live.stale(), false);
  live.applyPosition({ record: REC, received_at: "2025-10-26T14:32:10Z", age_s: 3, stale: false, now: "2025-10-26T14:32:10Z" });
  assert.equal(live.ageS(), 3);
  assert.equal(live.stale(), false);
  wall += 70_000;
  assert.equal(live.ageS(), 73);
  assert.equal(live.stale(), true);
  assert.equal(live.lastFixLabel(), "14:32:07 UTC (underway)");
  assert.equal(live.nowIso(), "2025-10-26T14:33:20Z");
  assert.equal(live.record.lat, 32);
});

test("snapshot seeds record, projection and clock", () => {
  const live = createLiveState({ staleAfterS: 60, wall: () => 0 });
  live.applySnapshot({
    record: REC,
    received_at: "2025-10-26T14:32:07Z",
    age_s: 0,
    stale: false,
    now: "2025-10-26T14:32:07Z",
    feed: { kind: "udp", label: "udp 0.0.0.0:10110" },
    projection: { state: "transit", target_id: "s1", rows: [] },
    current_version: 7,
  });
  assert.equal(live.projection.target_id, "s1");
  assert.equal(live.feed.label, "udp 0.0.0.0:10110");
  assert.equal(live.currentVersion, 7);
  assert.equal(live.nowIso(), "2025-10-26T14:32:07Z");
});

test("stale event fires on transitions only", () => {
  let wall = 0;
  const live = createLiveState({ staleAfterS: 60, wall: () => wall });
  const seen = [];
  live.on("stale", (v) => seen.push(v));
  live.applyPosition({ record: { ...REC, source: "udp:GGA" }, now: "2025-10-26T14:32:07Z" });
  live.tick();
  wall = 61_000;
  live.tick();
  live.tick();
  live.applyPosition({ record: { ...REC, time: "2025-10-26T14:33:09Z", source: "udp:GGA" }, now: "2025-10-26T14:33:09Z" });
  live.tick();
  assert.deepEqual(seen, [true, false]);
});

test("follow turns off on a user move and back on request", () => {
  const live = createLiveState({});
  live.setFollow(true);
  live.userMoved();
  assert.equal(live.follow, false);
  live.setFollow(true);
  assert.equal(live.follow, true);
});

test("projection replaces and exposes rows, position listeners fire", () => {
  const live = createLiveState({});
  const got = [];
  live.on("position", (r) => got.push(r.lat));
  live.on("projection", (p) => got.push(p.state));
  live.applyProjection({ now: "2025-10-26T14:32:07Z", current_version: 3, summary: { state: "transit", target_id: "s1", rows: [{ item_id: "s1", delta_hours: 1.5 }] } });
  live.applyPosition({ record: REC, now: "2025-10-26T14:32:07Z" });
  assert.equal(live.projection.rows[0].delta_hours, 1.5);
  assert.equal(live.currentVersion, 3);
  assert.deepEqual(got, ["transit", 32]);
});

test("track buffer appends at the log interval and stays capped", () => {
  const buf = createTrackBuffer({ intervalS: 10, max: 5 });
  assert.equal(buf.push(-16, 32, "2025-10-26T10:00:00Z"), true);
  assert.equal(buf.push(-16.001, 32, "2025-10-26T10:00:01Z"), false); // 1 s later: skipped
  assert.equal(buf.push(-16.002, 32, "2025-10-26T10:00:10Z"), true);
  assert.equal(buf.coords.length, 2);
  for (let k = 2; k < 12; k++) buf.push(-16 - k * 0.001, 32, `2025-10-26T10:${String(k).padStart(2, "0")}:00Z`);
  assert.ok(buf.coords.length <= 5);
  assert.deepEqual(buf.coords[buf.coords.length - 1], [-16.011, 32]);
  buf.reset([[-17, 33], [-17.1, 33]]);
  assert.equal(buf.coords.length, 2);
  assert.equal(buf.push(-17.2, 33, "2025-10-26T11:00:00Z"), true);
});

test("renders are deferred while a field in the panel has focus", () => {
  const input = {};
  const panel = { contains: (el) => el === input };
  const other = { contains: () => false };
  assert.equal(shouldDeferRender(input, [panel, other]), true);
  assert.equal(shouldDeferRender({}, [panel, other]), false);
  assert.equal(shouldDeferRender(null, [panel]), false);
});

test("wall clock before the first event", () => {
  const live = createLiveState({ wall: () => Date.UTC(2026, 10, 15, 12, 0, 0) });
  assert.equal(live.nowIso(), "2026-11-15T12:00:00Z");
});

test("only text entry defers a render, not a focused button", () => {
  const panel = { contains: (el) => Boolean(el && el.inPanel) };
  const text = { inPanel: true, tagName: "INPUT", type: "text" };
  const button = { inPanel: true, tagName: "BUTTON" };
  const check = { inPanel: true, tagName: "INPUT", type: "checkbox" };
  const area = { inPanel: true, tagName: "TEXTAREA" };
  const select = { inPanel: true, tagName: "SELECT" };
  const outside = { inPanel: false, tagName: "INPUT", type: "text" };
  assert.equal(isTypingIn(text, [panel]), true);
  // a select counts: arrow keys change it one step at a time and a panel rebuild would drop its focus
  assert.equal(isTypingIn(select, [panel]), true);
  assert.equal(isTypingIn(area, [panel]), true);
  assert.equal(isTypingIn(button, [panel]), false);
  assert.equal(isTypingIn(check, [panel]), false);
  assert.equal(isTypingIn(outside, [panel]), false);
  assert.equal(isTypingIn(null, [panel]), false);
});

test("age line shows the feed error beside a fix age", () => {
  assert.deepEqual(ageLine({ ageS: 420, stale: true, feedError: "replay ended", feedLabel: "replay" }), {
    text: "last fix 7 min ago · feed error: replay ended",
    cls: "age stale",
  });
  assert.deepEqual(ageLine({ ageS: 5, stale: false, feedError: "socket closed", feedLabel: "udp" }), {
    text: "fix 5 s ago · feed error: socket closed",
    cls: "age stale",
  });
});

test("age line without a fix names the error, the feed, or no feed", () => {
  assert.deepEqual(ageLine({ ageS: null, stale: false, feedError: "bind failed", feedLabel: "udp" }), {
    text: "feed error: bind failed",
    cls: "age stale",
  });
  assert.deepEqual(ageLine({ ageS: null, stale: false, feedError: null, feedLabel: "udp 10110" }), {
    text: "waiting for udp 10110",
    cls: "age dim",
  });
  assert.deepEqual(ageLine({ ageS: null, stale: false, feedError: null, feedLabel: undefined }), {
    text: "no position feed",
    cls: "age dim",
  });
  assert.deepEqual(ageLine({ ageS: 5, stale: false, feedError: null, feedLabel: "udp" }), {
    text: "fix 5 s ago",
    cls: "age dim",
  });
});

test("leaving the first port is keyed on the plan's first item, not on a missing eta", () => {
  const plan = { items: [{ id: "p0", kind: "port" }, { id: "s1", kind: "station" }, { id: "p1", kind: "port" }] };
  assert.equal(leavingFirstPort({ state: "transit", eta: null, target_id: "p0" }, plan), true);
  assert.equal(leavingFirstPort({ state: "transit", eta: null, target_id: "p1" }, plan), false);
  assert.equal(leavingFirstPort({ state: "transit", eta: "2027-03-01T10:00:00Z", target_id: "p0" }, plan), false);
  assert.equal(leavingFirstPort({ state: "on_station", eta: null, target_id: "p0" }, plan), false);
  assert.equal(leavingFirstPort(null, plan), false);
  assert.equal(leavingFirstPort({ state: "transit", eta: null, target_id: "p0" }, null), false);
});
