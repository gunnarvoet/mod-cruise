// Compare two plans by item id. Pure, tested in node.

import { distanceNm } from "./geo.js";
import { itemPositions } from "./items.js";

const POSITION_KEYS = ["position", "start", "end", "points"];

// The largest move of any vertex, or 0 when the vertex count changed (reported as a
// changed "points" field instead) or the item has no position.
function movedBy(a, b) {
  const pa = itemPositions(a);
  const pb = itemPositions(b);
  if (!pa.length || pa.length !== pb.length) return 0;
  let worst = 0;
  for (let k = 0; k < pa.length; k++) {
    worst = Math.max(worst, distanceNm(pa[k][0], pa[k][1], pb[k][0], pb[k][1]));
  }
  return worst;
}

function changedFields(a, b) {
  const keys = new Set([...Object.keys(a), ...Object.keys(b)]);
  const out = [];
  for (const k of keys) {
    if (POSITION_KEYS.includes(k) || k === "actual") continue;
    if (JSON.stringify(a[k]) !== JSON.stringify(b[k])) out.push(k);
  }
  return out.sort();
}

// Returns {added, removed, moved: [{id, distance_nm}], reordered, changed: [{id, fields}]}
// where `a` is the reference (for example the compare version) and `b` the current plan.
export function diffPlans(a, b) {
  const byA = new Map(a.items.map((it) => [it.id, it]));
  const byB = new Map(b.items.map((it) => [it.id, it]));
  const added = b.items.filter((it) => !byA.has(it.id)).map((it) => it.id);
  const removed = a.items.filter((it) => !byB.has(it.id)).map((it) => it.id);
  const moved = [];
  const changed = [];
  for (const [id, itemB] of byB) {
    const itemA = byA.get(id);
    if (!itemA) continue;
    const d = movedBy(itemA, itemB);
    if (d > 1e-6) moved.push({ id, distance_nm: d });
    const fields = changedFields(itemA, itemB);
    if (itemPositions(itemA).length !== itemPositions(itemB).length) fields.push("points");
    if (fields.length) changed.push({ id, fields: fields.sort() });
  }
  const commonA = a.items.map((it) => it.id).filter((id) => byB.has(id));
  const commonB = b.items.map((it) => it.id).filter((id) => byA.has(id));
  const reordered = commonA.filter((id, k) => commonB[k] !== id);
  return { added, removed, moved, reordered, changed };
}
