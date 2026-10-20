import { test } from "node:test";
import assert from "node:assert/strict";

import { attachHandle, createColumns } from "../../src/modcruise/web/static/columns.js";

function memStorage(init = {}) {
  const m = { ...init };
  return { getItem: (k) => m[k] ?? null, setItem: (k, v) => { m[k] = v; }, m };
}
// A handle element that only takes listeners and reports pointer captures.
function fakeHandle() {
  const listeners = {};
  const captured = [];
  return {
    captured,
    addEventListener: (type, fn) => (listeners[type] = fn),
    setPointerCapture: (id) => captured.push(["set", id]),
    releasePointerCapture: (id) => captured.push(["release", id]),
    fire: (type, ev) => listeners[type]?.({ preventDefault() {}, pointerId: 7, ...ev }),
  };
}

test("width is the default until set, and set clamps, rounds, and remembers", () => {
  const s = memStorage();
  const c = createColumns({ storage: s, defaults: { schedule: 420, panels: 340 }, min: 200, max: 800 });
  assert.equal(c.width("schedule"), 420);
  assert.equal(c.set("schedule", 455.6), 456);
  assert.equal(c.width("schedule"), 456);
  assert.equal(c.set("panels", 50), 200);
  assert.equal(c.set("panels", 5000), 800);
  assert.deepEqual(JSON.parse(s.getItem("modcruise:columns")), { schedule: 456, panels: 800 });
  const c2 = createColumns({ storage: s, defaults: { schedule: 420, panels: 340 } });
  assert.equal(c2.width("schedule"), 456);
  assert.equal(c2.width("panels"), 800);
});

test("a stored value that is not a number in range is ignored", () => {
  for (const raw of ["null", "[]", "oops", JSON.stringify({ schedule: "wide" }), JSON.stringify({ schedule: 10 }), JSON.stringify({ schedule: 1e9 })]) {
    const c = createColumns({ storage: memStorage({ "modcruise:columns": raw }), defaults: { schedule: 420 }, min: 200, max: 800 });
    assert.equal(c.width("schedule"), 420, raw);
  }
});

test("dragging a handle resizes the column on its side and applies the width", () => {
  const c = createColumns({ storage: memStorage(), defaults: { schedule: 400, panels: 300 }, min: 200, max: 800 });
  const applied = [];
  const left = fakeHandle();
  attachHandle(left, { columns: c, name: "schedule", side: "left", apply: (name, px) => applied.push([name, px]) });
  left.fire("pointerdown", { clientX: 100 });
  left.fire("pointermove", { clientX: 150 });
  assert.equal(c.width("schedule"), 450);
  assert.deepEqual(applied.at(-1), ["schedule", 450]);
  left.fire("pointerup", { clientX: 150 });
  left.fire("pointermove", { clientX: 900 });
  assert.equal(c.width("schedule"), 450, "no drag after pointerup");
  assert.deepEqual(left.captured, [["set", 7], ["release", 7]]);
  // a right-hand column grows when the pointer moves left
  const right = fakeHandle();
  attachHandle(right, { columns: c, name: "panels", side: "right", apply: (name, px) => applied.push([name, px]) });
  right.fire("pointerdown", { clientX: 1000 });
  right.fire("pointermove", { clientX: 940 });
  assert.equal(c.width("panels"), 360);
  right.fire("pointermove", { clientX: 1900 });
  assert.equal(c.width("panels"), 200, "clamped at min");
});
