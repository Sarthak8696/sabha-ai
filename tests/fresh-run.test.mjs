import assert from "node:assert/strict";
import test from "node:test";

import { RUN_KEY, offersFreshRun, startFreshRun } from "../sabha/web_assets/fresh-run.mjs";

test("only a used-up run is fixed by starting a new one", () => {
  assert.equal(offersFreshRun("run"), true);
  assert.equal(offersFreshRun("day"), false);   // every run shares the daily limit
  assert.equal(offersFreshRun("reply"), false);
  assert.equal(offersFreshRun(null), false);
  assert.equal(offersFreshRun(undefined), false);
});

test("a fresh run forgets the saved run and reopens the Ask view", () => {
  const saved = new Map([[RUN_KEY, "old-run"], ["unrelated", "keep"]]);
  let opened;
  startFreshRun({ storage: { removeItem: key => saved.delete(key) }, navigate: path => { opened = path; } });
  assert.equal(saved.has(RUN_KEY), false);
  assert.equal(saved.get("unrelated"), "keep");
  assert.equal(opened, "/admin#ask");   // no ?run=, so the page creates a new run
});

test("blocked browser storage does not stop a fresh run", () => {
  let opened;
  startFreshRun({ storage: { removeItem() { throw new DOMException("blocked", "SecurityError"); } }, navigate: path => { opened = path; } });
  assert.equal(opened, "/admin#ask");
});
