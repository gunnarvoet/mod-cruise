import { test } from "node:test";
import assert from "node:assert/strict";

import { api } from "../../src/modcruise/web/static/api.js";

function captureFetch(calls) {
  return async (url, init) => {
    calls.push({ url, init });
    return { ok: true, status: 200, text: async () => "{}" };
  };
}

test("compute carries a timeout signal, so a hung request cannot stall the editor", async () => {
  const calls = [];
  const real = globalThis.fetch;
  globalThis.fetch = captureFetch(calls);
  try {
    await api.compute({ items: [] });
    await api.getPlan();
  } finally {
    globalThis.fetch = real;
  }
  assert.equal(calls[0].url, "/api/compute");
  assert.ok(calls[0].init.signal instanceof AbortSignal);
  assert.equal(calls[1].init.signal, undefined);
});
