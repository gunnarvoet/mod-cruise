import { test } from "node:test";
import assert from "node:assert/strict";

import { createState } from "../../src/modcruise/web/static/state.js";

function stubStorage() {
  const m = new Map();
  return {
    getItem: (k) => (m.has(k) ? m.get(k) : null),
    setItem: (k, v) => m.set(k, String(v)),
    removeItem: (k) => m.delete(k),
    keys: () => [...m.keys()],
  };
}

function plan() {
  return {
    format_version: 1,
    meta: { version: 2, author: "t", saved_at: "2027-03-01T00:00:00Z", message: "m" },
    params: {},
    items: [{ id: "s1", kind: "station", name: "S1", position: { lat: 1, lon: 1 } }],
    anchor: null,
  };
}

test("apply, undo, redo", () => {
  const s = createState({ storage: stubStorage(), cruiseId: "c" });
  s.load(plan());
  assert.equal(s.dirty, false);
  s.apply("move", (p) => {
    p.items[0].position.lat = 2;
  });
  assert.equal(s.plan.items[0].position.lat, 2);
  assert.equal(s.dirty, true);
  assert.ok(s.canUndo && !s.canRedo);
  s.undo();
  assert.equal(s.plan.items[0].position.lat, 1);
  assert.ok(!s.canUndo && s.canRedo);
  s.redo();
  assert.equal(s.plan.items[0].position.lat, 2);
  s.undo();
  s.apply("rename", (p) => {
    p.items[0].name = "X";
  });
  assert.ok(!s.canRedo, "a new apply clears redo");
});

test("apply does not mutate the previous plan", () => {
  const s = createState({ storage: stubStorage(), cruiseId: "c" });
  s.load(plan());
  const before = s.plan;
  s.apply("move", (p) => {
    p.items[0].position.lat = 2;
  });
  assert.equal(before.items[0].position.lat, 1);
});

test("revertTo pops the undo stack to a depth and leaves redo alone", () => {
  const s = createState({ storage: stubStorage(), cruiseId: "c" });
  s.load({ meta: { version: 1 }, items: [] });
  s.apply("a", (p) => p.items.push({ id: "a" }));
  s.apply("b", (p) => p.items.push({ id: "b" }));
  s.apply("c", (p) => p.items.push({ id: "c" }));
  assert.equal(s.depth, 3);
  const labels = [];
  s.on("change", (ev) => labels.push(ev.label));
  s.revertTo(1);
  assert.deepEqual(s.plan.items.map((i) => i.id), ["a"]);
  assert.equal(s.depth, 1);
  assert.deepEqual(labels, ["revert"]);
  s.revertTo(5);
  assert.equal(s.depth, 1);
  assert.equal(s.canRedo, false);
  assert.ok(s.canUndo);
  s.undo();
  assert.deepEqual(s.plan.items, []);
});

test("draft is written on apply, kept by load, cleared on demand", () => {
  const storage = stubStorage();
  const s = createState({ storage, cruiseId: "c" });
  s.load(plan());
  assert.equal(s.draft(), null);
  s.apply("move", (p) => {
    p.items[0].position.lat = 3;
  });
  assert.deepEqual(storage.keys(), ["modcruise:draft:c"]);
  const d = s.draft();
  assert.equal(d.baseVersion, 2);
  assert.equal(d.plan.items[0].position.lat, 3);
  assert.ok(typeof d.savedAt === "string");
  s.load(plan());
  assert.ok(!s.canUndo && !s.dirty);
  assert.equal(s.draft().baseVersion, 2, "load leaves the draft for the restore offer");
  s.clearDraft();
  assert.equal(s.draft(), null);
});

test("change events fire with the label and selection helpers work", () => {
  const s = createState({ storage: stubStorage(), cruiseId: "c" });
  s.load(plan());
  const labels = [];
  s.on("change", (ev) => labels.push(ev.label));
  s.apply("move", () => {});
  s.undo();
  assert.deepEqual(labels, ["move", "undo"]);
  s.select("s1");
  assert.deepEqual([...s.selection], ["s1"]);
  s.select("s2", true);
  assert.deepEqual([...s.selection], ["s1", "s2"]);
  s.select("s3");
  assert.deepEqual([...s.selection], ["s3"]);
  s.clearSelection();
  assert.equal(s.selection.size, 0);
});

test("storage failures do not break apply", () => {
  const broken = {
    getItem: () => {
      throw new Error("blocked");
    },
    setItem: () => {
      throw new Error("blocked");
    },
    removeItem: () => {},
  };
  const s = createState({ storage: broken, cruiseId: "c" });
  s.load(plan());
  s.apply("move", (p) => {
    p.items[0].position.lat = 5;
  });
  assert.equal(s.plan.items[0].position.lat, 5);
  assert.equal(s.draft(), null);
});

test("restoreDraft keeps the draft base version so a stale save meets the 409", () => {

  const storage = stubStorage();

  const s = createState({ storage, cruiseId: "c" });

  s.load(plan()); // v2

  s.apply("move", (p) => {

    p.items[0].position.lat = 5;

  });

  const s2 = createState({ storage, cruiseId: "c" });

  const current = plan();

  current.meta.version = 5;

  s2.load(current);

  assert.equal(s2.restoreDraft(), true);

  assert.equal(s2.baseVersion, 2);

  assert.equal(s2.plan.items[0].position.lat, 5);

  assert.equal(s2.dirty, true);

});



test("read only makes apply a no-op and keeps the draft untouched", () => {

  const storage = stubStorage();

  const s = createState({ storage, cruiseId: "c" });

  s.load(plan());

  s.readOnly = true;

  let refused = 0;

  s.on("readonly", () => refused++);

  s.apply("move", (p) => {

    p.items[0].position.lat = 5;

  });

  assert.equal(s.plan.items[0].position.lat, 1);

  assert.equal(s.dirty, false);

  assert.equal(s.canUndo, false);

  assert.equal(s.draft(), null);

  assert.equal(refused, 1);

  s.readOnly = false;

  s.apply("move", (p) => {

    p.items[0].position.lat = 5;

  });

  assert.equal(s.plan.items[0].position.lat, 5);

});

test("dirty follows the saved snapshot, not the undo stack", () => {
  const s = createState({ storage: stubStorage(), cruiseId: "c" });
  s.load(plan());
  s.apply("move", (p) => {
    p.items[0].position.lat = 2;
  });
  s.undo();
  assert.equal(s.dirty, false); // back at the saved plan
  s.apply("noop", () => {});
  assert.equal(s.dirty, false);
  s.apply("move", (p) => {
    p.items[0].position.lat = 2;
  });
  s.apply("back", (p) => {
    p.items[0].position.lat = 1;
  });
  assert.equal(s.dirty, false);
});

test("a restored draft stays dirty through undo", () => {
  const storage = stubStorage();
  const a = createState({ storage, cruiseId: "c" });
  a.load(plan());
  a.apply("move", (p) => {
    p.items[0].position.lat = 5;
  });
  const b = createState({ storage, cruiseId: "c" });
  assert.equal(b.restoreDraft(), true);
  b.apply("move", (p) => {
    p.items[0].position.lat = 6;
  });
  b.undo();
  assert.equal(b.plan.items[0].position.lat, 5);
  assert.equal(b.dirty, true);
});

test("markSaved clears read only", () => {
  const s = createState({ storage: stubStorage(), cruiseId: "c" });
  s.load(plan());
  s.readOnly = true;
  s.markSaved({ ...plan(), meta: { ...plan().meta, version: 3 } });
  assert.equal(s.readOnly, false);
  assert.equal(s.baseVersion, 3);
});

test("the stored draft follows dirty: gone once the plan is back at the saved state", () => {
  const storage = stubStorage();
  const s = createState({ storage, cruiseId: "c" });
  s.load(plan());
  s.apply("move", (p) => {
    p.items[0].position.lat = 2;
  });
  assert.ok(s.draft());
  s.undo();
  assert.equal(s.dirty, false);
  assert.equal(s.draft(), null);
  s.redo();
  assert.ok(s.draft());
  s.undo();
  s.apply("noop", () => {}); // apply drops the redo stack, so this comes last
  assert.equal(s.draft(), null);
});

test("markSaved can keep the stored draft for a later offer", () => {
  const storage = stubStorage();
  const s = createState({ storage, cruiseId: "c" });
  s.load(plan());
  s.apply("move", (p) => {
    p.items[0].position.lat = 2;
  });
  const v3 = { ...plan(), meta: { ...plan().meta, version: 3 } };
  s.markSaved(v3, { keepDraft: true });
  assert.ok(s.draft(), "draft kept");
  assert.equal(s.dirty, false);
  s.markSaved(v3);
  assert.equal(s.draft(), null);
});

test("revertTo drops the redo stack, so a refused edit cannot come back by redo", () => {
  const s = createState({ storage: stubStorage(), cruiseId: "c" });
  s.load({ meta: { version: 1 }, items: [] });
  s.apply("a", (p) => p.items.push({ id: "a" }));
  s.apply("b", (p) => p.items.push({ id: "b" }));
  s.undo();
  assert.ok(s.canRedo);
  s.revertTo(0);
  assert.deepEqual(s.plan.items, []);
  assert.equal(s.canRedo, false);
});

test("generation moves on load, save and draft restore, not on apply", () => {
  const storage = stubStorage();
  const s = createState({ storage, cruiseId: "c" });
  const g0 = s.generation;
  s.load({ meta: { version: 1 }, items: [] });
  const g1 = s.generation;
  assert.notEqual(g1, g0);
  s.apply("a", (p) => p.items.push({ id: "a" }));
  assert.equal(s.generation, g1);
  s.markSaved({ meta: { version: 2 }, items: [{ id: "a" }] });
  const g2 = s.generation;
  assert.notEqual(g2, g1);
  s.apply("b", (p) => p.items.push({ id: "b" }));
  assert.ok(s.restoreDraft());
  assert.notEqual(s.generation, g2);
});
