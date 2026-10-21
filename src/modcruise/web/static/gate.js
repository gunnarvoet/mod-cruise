// The hard-zone gate: which violations an edit introduced. No DOM, tested with node.

// The hard violations of `after` whose key is not in `before`. A null `before` means
// no result is known yet, and an edit is never refused against an unknown baseline.
export function freshHardViolations(before, after) {
  if (!before) return [];
  const known = new Set(before.map((v) => v.key));
  return (after ?? []).filter((v) => v.mode === "hard" && !known.has(v.key));
}
