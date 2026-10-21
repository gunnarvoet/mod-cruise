import { test } from "node:test";
import assert from "node:assert/strict";

import { createComputeQueue, freshHardViolations } from "../../src/modcruise/web/static/gate.js";

const v = (key, mode) => ({ key, mode, item_id: key.split(":")[0], zone_name: "cable" });

test("fresh hard violations are the hard keys not in the baseline", () => {
  const before = [v("s1:cable", "hard"), v("s2:cable", "soft")];
  const after = [v("s1:cable", "hard"), v("s2:cable", "hard"), v("s3:cable", "hard"), v("s4:cable", "soft")];
  // a key known before is not fresh, whatever its mode was then
  assert.deepEqual(freshHardViolations(before, after).map((x) => x.key), ["s3:cable"]);
  assert.deepEqual(freshHardViolations(after, before), []);
});

test("no baseline refuses nothing", () => {
  assert.deepEqual(freshHardViolations(null, [v("s1:cable", "hard")]), []);
});

// a compute whose promises the test settles by hand, in order
function harness({ gated = () => true } = {}) {
  const pendingComputes = [];
  const events = [];
  let depth = 1;
  let generation = 0;
  let baseline = [];
  const hooks = {
    // swapped by the tests that need a misbehaving callback
    onResult: (result, info) => {
      baseline = result.violations;
      events.push(["result", result.id, info.superseded]);
    },
  };
  const q = createComputeQueue({
    compute: (plan) => new Promise((resolve, reject) => pendingComputes.push({ plan, resolve, reject })),
    snapshot: () => ({ plan: { depth }, depth, generation }),
    isGated: gated,
    baseline: () => baseline,
    onResult: (result, info) => hooks.onResult(result, info),
    onRefused: (info) => {
      events.push(["refused", info.fresh.map((x) => x.key), info.depth, info.more]);
      depth = info.depth - 1;
      q.run("revert"); // what state.revertTo's change event does
    },
    onError: (e) => events.push(["error", e.message]),
  });
  const settle = (id, violations = []) => pendingComputes.shift().resolve({ id, violations });
  const fail = (msg) => pendingComputes.shift().reject(new Error(msg));
  const tick = () => new Promise((r) => setTimeout(r, 0));
  return { q, hooks, events, settle, fail, tick, pendingComputes, edit: () => (depth += 1), bump: () => (generation += 1) };
}

test("a burst: the second edit waits and computes after the first result", async () => {
  const h = harness();
  h.q.run("a");
  h.edit();
  h.q.run("b");
  assert.equal(h.pendingComputes.length, 1);
  assert.equal(h.q.pending, "b");
  h.settle("A");
  await h.tick();
  assert.deepEqual(h.events, [["result", "A", true]]);
  assert.equal(h.pendingComputes.length, 1);
  h.settle("B");
  await h.tick();
  assert.deepEqual(h.events.at(-1), ["result", "B", false]);
  assert.equal(h.q.inFlight, false);
});

test("an error runs the pending label", async () => {
  const h = harness();
  h.q.run("a");
  h.q.run("b");
  h.fail("boom");
  await h.tick();
  assert.deepEqual(h.events, [["error", "boom"]]);
  assert.equal(h.pendingComputes.length, 1);
});

test("a refusal reverts to the request depth, reports a later edit, and queues the revert once", async () => {
  const h = harness();
  h.q.run("a"); // depth 1
  h.edit(); // depth 2, made while a computes
  h.q.run("b");
  h.settle("A", [v("s1:cable", "hard")]);
  await h.tick();
  assert.deepEqual(h.events, [["refused", ["s1:cable"], 1, true]]);
  assert.equal(h.pendingComputes.length, 1); // the revert compute, not b's
  h.settle("R");
  await h.tick();
  assert.deepEqual(h.events.at(-1), ["result", "R", false]);
  assert.equal(h.pendingComputes.length, 0);
});

// An undo in a burst means the next result cannot be pinned on one edit: the compute
// runs ungated, so a violation a later move introduces is not refused (it shows in
// the result as the new baseline). Gating it would blame the move for a violation the
// undo brought back and revert the move for nothing.
test("an ungated pending label is kept under a later gated one, a gated one is replaced", async () => {
  const h = harness({ gated: (l) => l !== "undo" });
  h.q.run("a");
  h.q.run("undo");
  h.q.run("rename");
  assert.equal(h.q.pending, "undo");
  h.settle("A");
  await h.tick();
  h.settle("U", [v("s1:cable", "hard")]); // not gated: no refusal
  await h.tick();
  assert.deepEqual(h.events.at(-1), ["result", "U", false]);
  const g = harness();
  g.q.run("a");
  g.q.run("b");
  g.q.run("c");
  assert.equal(g.q.pending, "c");
});

test("a moved generation skips the gate", async () => {
  const h = harness();
  h.q.run("a");
  h.bump(); // a load or save landed during the compute
  h.settle("A", [v("s1:cable", "hard")]);
  await h.tick();
  assert.deepEqual(h.events, [["result", "A", false]]);
});

test("a held superseded result is delivered when the follow-up compute fails", async () => {
  const h = harness();
  h.q.run("a");
  h.q.run("b");
  h.settle("A");
  await h.tick();
  assert.deepEqual(h.events, [["result", "A", true]]); // held: not drawn yet
  h.fail("link down");
  await h.tick();
  // the screen gets A after all, before the error
  assert.deepEqual(h.events.slice(1), [["result", "A", false], ["error", "link down"]]);
  h.q.run("c");
  h.fail("still down");
  await h.tick();
  assert.deepEqual(h.events.at(-1), ["error", "still down"]); // delivered once, not again
});

test("a refused follow-up keeps the held result until the revert lands", async () => {
  const h = harness();
  h.q.run("a");
  h.edit();
  h.q.run("b");
  h.settle("A");
  await h.tick();
  h.settle("B", [v("s1:cable", "hard")]); // b refused: the revert is queued
  await h.tick();
  assert.deepEqual(h.events.at(-1), ["refused", ["s1:cable"], 2, false]); // b's own depth, no later edit
  h.settle("R"); // the revert compute succeeds and clears the held A
  await h.tick();
  assert.deepEqual(h.events.at(-1), ["result", "R", false]);
  h.q.run("c");
  h.fail("down");
  await h.tick();
  assert.deepEqual(h.events.slice(-1), [["error", "down"]]); // A is not drawn again
});

test("a refused follow-up whose revert fails draws the held result once", async () => {
  const h = harness();
  h.q.run("a");
  h.edit();
  h.q.run("b");
  h.settle("A");
  await h.tick();
  h.settle("B", [v("s1:cable", "hard")]);
  await h.tick();
  h.fail("down"); // the revert compute fails: A matches the reverted plan and is drawn
  await h.tick();
  assert.deepEqual(h.events.slice(-2), [["result", "A", false], ["error", "down"]]);
});

test("a render error during the held draw does not swallow the compute error", async () => {
  const h = harness();
  const draw = h.hooks.onResult;
  h.hooks.onResult = (r, info) => {
    if (!info.superseded) throw new Error("render failed");
    draw(r, info);
  };
  h.q.run("a");
  h.q.run("b");
  h.settle("A");
  await h.tick();
  h.fail("down");
  await h.tick();
  assert.deepEqual(h.events.at(-1), ["error", "down"]);
  assert.equal(h.q.inFlight, false);
});
