import { test } from "node:test";
import assert from "node:assert/strict";

import { freshHardViolations } from "../../src/modcruise/web/static/gate.js";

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
