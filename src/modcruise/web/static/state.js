// The plan in memory: undo and redo over plan snapshots, the dirty flag, the
// unsaved draft in browser storage, and the selection. No DOM: tested in node.

const clone = (v) => (typeof structuredClone === "function" ? structuredClone(v) : JSON.parse(JSON.stringify(v)));

export function createState({ storage, cruiseId }) {
  const key = `modcruise:draft:${cruiseId}`;
  const listeners = { change: [] };
  let plan = null;
  let baseVersion = null;
  let readOnly = false;
  let undoStack = [];
  let redoStack = [];
  let generation = 0; // bumped when the plan is replaced wholesale: load, save, draft restore
  // JSON of the plan as last loaded or saved; null after a draft restore, whose
  // saved counterpart is unknown, so the draft counts as dirty until saved.
  let savedJson = null;

  function emit(event, detail) {
    for (const fn of listeners[event] ?? []) fn(detail);
  }

  function writeDraft() {
    try {
      storage.setItem(
        key,
        JSON.stringify({ baseVersion, plan, savedAt: new Date().toISOString() }),
      );
    } catch (e) {
      /* storage blocked or full: the draft is a convenience, editing goes on */
    }
  }

  // The stored draft mirrors dirty: a plan back at its saved state leaves no draft
  // behind, so a reload never offers edits that are not there.
  function syncDraft() {
    if (state.dirty) writeDraft();
    else state.clearDraft();
  }

  const state = {
    get plan() {
      return plan;
    },
    get dirty() {
      if (plan === null) return false;
      return savedJson === null || JSON.stringify(plan) !== savedJson;
    },
    get baseVersion() {
      return baseVersion;
    },
    // A version opened for viewing: apply refuses and emits "readonly" instead.
    get readOnly() {
      return readOnly;
    },
    set readOnly(v) {
      readOnly = Boolean(v);
    },
    get canUndo() {
      return undoStack.length > 0;
    },
    get canRedo() {
      return redoStack.length > 0;
    },
    // The undo stack length: what revertTo takes to drop every edit after a point.
    get depth() {
      return undoStack.length;
    },
    // Which plan lineage the undo stack belongs to: a compute started under one
    // generation must not revert edits of the next.
    get generation() {
      return generation;
    },
    selection: new Set(),

    load(newPlan) {
      plan = clone(newPlan);
      baseVersion = newPlan?.meta?.version ?? null;
      undoStack = [];
      redoStack = [];
      savedJson = JSON.stringify(plan);
      state.selection.clear();
      generation += 1;
      emit("change", { label: "load" });
    },

    apply(label, mutate) {
      if (readOnly) {
        emit("readonly", { label });
        return;
      }
      const next = clone(plan);
      mutate(next);
      undoStack.push(plan);
      redoStack = [];
      plan = next;
      syncDraft();
      emit("change", { label });
    },

    // Discard every apply above `depth`, for an edit the server refused because of
    // a hard zone violation, and any edit made while that compute was in flight.
    // The redo stack goes too: anything in it was applied after the refused edit
    // and contains it, and redo never passes the gate.
    revertTo(depth) {
      if (undoStack.length <= depth) return;
      while (undoStack.length > depth) plan = undoStack.pop();
      redoStack = [];
      syncDraft();
      emit("change", { label: "revert" });
    },

    undo() {
      if (!undoStack.length) return;
      redoStack.push(plan);
      plan = undoStack.pop();
      syncDraft();
      emit("change", { label: "undo" });
    },

    redo() {
      if (!redoStack.length) return;
      undoStack.push(plan);
      plan = redoStack.pop();
      syncDraft();
      emit("change", { label: "redo" });
    },

    // Mark the current plan as saved: stacks are cleared and the draft removed,
    // unless keepDraft asks to hold it for a later offer (a restore while edits exist).
    markSaved(savedPlan, { keepDraft = false } = {}) {
      plan = clone(savedPlan);
      baseVersion = savedPlan?.meta?.version ?? baseVersion;
      undoStack = [];
      redoStack = [];
      savedJson = JSON.stringify(plan);
      readOnly = false; // a save or restore makes this plan the current one
      if (!keepDraft) state.clearDraft();
      generation += 1;
      emit("change", { label: "saved" });
    },

    // Load the stored draft with its own base version, so a save from a draft
    // based on an older version meets the server's stale-version check.
    restoreDraft() {
      const d = state.draft();
      if (!d?.plan) return false;
      plan = clone(d.plan);
      baseVersion = d.baseVersion ?? d.plan.meta?.version ?? null;
      undoStack = [];
      redoStack = [];
      savedJson = null;
      state.selection.clear();
      generation += 1;
      emit("change", { label: "draft" });
      return true;
    },

    draft() {
      try {
        const raw = storage.getItem(key);
        return raw ? JSON.parse(raw) : null;
      } catch (e) {
        return null;
      }
    },

    clearDraft() {
      try {
        storage.removeItem(key);
      } catch (e) {
        /* nothing to clear */
      }
    },

    on(event, fn) {
      (listeners[event] ??= []).push(fn);
      return () => {
        listeners[event] = listeners[event].filter((f) => f !== fn);
      };
    },

    select(id, extend = false) {
      if (!extend) state.selection.clear();
      state.selection.add(id);
      emit("change", { label: "select" });
    },

    clearSelection() {
      state.selection.clear();
      emit("change", { label: "select" });
    },
  };
  return state;
}
