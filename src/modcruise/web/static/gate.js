// The hard-zone gate and the editor's compute queue. No DOM, tested with node.

// The hard violations of `after` whose key is not in `before`. A null `before` means
// no result is known yet, and an edit is never refused against an unknown baseline.
export function freshHardViolations(before, after) {
  if (!before) return [];
  const known = new Set(before.map((v) => v.key));
  return (after ?? []).filter((v) => v.mode === "hard" && !known.has(v.key));
}

// One compute request in flight at a time. A label that arrives meanwhile waits in
// `pending` and runs when the result lands, so every result is gated against the
// result before it and a refused edit is the one that was computed. Two edits inside
// one round trip used to be dropped and compared out of order, and the gate then
// reverted the wrong edit.
//
// compute(plan): a promise of the result. snapshot(): { plan, depth, generation } of the
// editor state. isGated(label): whether an edit label passes the gate. baseline(): the
// violations of the last known result, or null. onResult(result, { superseded }),
// onRefused({ fresh, depth, more }), onError(e): the app's side of each outcome.
export function createComputeQueue({ compute, snapshot, isGated, baseline, onResult, onRefused, onError }) {
  let inFlight = false;
  let pending = null;

  async function run(label) {
    if (inFlight) {
      // an undo or load in the burst means the next result cannot be pinned on one
      // edit: an ungated label that is already waiting stays
      if (pending === null || isGated(pending)) pending = label;
      return;
    }
    inFlight = true;
    const { plan, depth, generation } = snapshot();
    try {
      let result;
      try {
        result = await compute(plan);
      } catch (e) {
        onError(e);
        return;
      }
      const now = snapshot();
      if (isGated(label) && now.generation === generation) {
        const fresh = freshHardViolations(baseline(), result.violations);
        if (fresh.length) {
          onRefused({ fresh, depth, more: now.depth > depth });
          return;
        }
      }
      onResult(result, { superseded: pending !== null });
    } finally {
      inFlight = false;
      if (pending !== null) {
        const next = pending;
        pending = null;
        run(next);
      }
    }
  }

  return {
    run,
    get inFlight() {
      return inFlight;
    },
    get pending() {
      return pending;
    },
  };
}
