import test from "node:test";
import assert from "node:assert/strict";

import { createStore, initialAppState } from "../../web/state.js";

test("store updates and notifies", () => {
  const store = createStore(initialAppState());
  let calls = 0;
  const unsubscribe = store.subscribe(() => { calls += 1; });
  store.set({ connection: "READY" });
  assert.equal(store.get().connection, "READY");
  assert.equal(calls, 1);
  unsubscribe();
  store.set({ connection: "IDLE" });
  assert.equal(calls, 1);
});
