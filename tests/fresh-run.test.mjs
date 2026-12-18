import assert from "node:assert/strict";
import test from "node:test";

import { RUN_KEY, offersFreshRun, openStandupRoom, startFreshRun } from "../sabha/web_assets/fresh-run.mjs";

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

// Opening the demo room: the current run's room while nothing has happened in it, a new run's room after.
function standupHarness({ room, newRun = { id: "new-run", room_id: "new-room" }, failCreate = false, brokenStorage = false }) {
  const log = { requests: [], saved: new Map(), opened: undefined };
  return {
    log,
    options: {
      run: "old-run", roomId: "old-room",
      request: async (path, options) => {
        log.requests.push(`${options?.method ?? "GET"} ${path}`);
        if (path.startsWith("/api/rooms/")) {
          if (room instanceof Error) throw room;
          return room;
        }
        if (failCreate) throw new Error("offline");
        return newRun;
      },
      storage: { setItem: (key, value) => { if (brokenStorage) throw new DOMException("blocked", "SecurityError"); log.saved.set(key, value); } },
      navigate: url => { log.opened = url; },
    },
  };
}

test("the demo room opens the current run while nothing has happened in it", async () => {
  const { log, options } = standupHarness({ room: { meeting: null, messages: [] } });
  await openStandupRoom(options);
  assert.deepEqual(log.requests, ["GET /api/rooms/old-room?demoRun=old-run"]);   // no new run
  assert.equal(log.saved.size, 0);
  assert.equal(log.opened, "/?room=old-room&demoRun=old-run");
});

test("the demo room starts a new run once a meeting has started in the current one", async () => {
  const { log, options } = standupHarness({ room: { meeting: { mode: "facilitator" }, messages: [{ id: "1" }] } });
  await openStandupRoom(options);
  assert.deepEqual(log.requests, ["GET /api/rooms/old-room?demoRun=old-run", "POST /api/demos"]);
  assert.equal(log.saved.get(RUN_KEY), "new-run");   // the dashboard follows the run the room is in
  assert.equal(log.opened, "/?room=new-room&demoRun=new-run");
});

test("a room with lines in it counts as used even if no meeting is recorded", async () => {
  const { log, options } = standupHarness({ room: { meeting: null, messages: [{ id: "1" }] } });
  await openStandupRoom(options);
  assert.equal(log.opened, "/?room=new-room&demoRun=new-run");
});

test("a run that can no longer be read is replaced", async () => {
  const { log, options } = standupHarness({ room: Object.assign(new Error("gone"), { status: 404 }) });
  await openStandupRoom(options);
  assert.equal(log.opened, "/?room=new-room&demoRun=new-run");
});

test("blocked browser storage does not stop the new standup from opening", async () => {
  const { log, options } = standupHarness({ room: { meeting: { mode: "facilitator" }, messages: [] }, brokenStorage: true });
  await openStandupRoom(options);
  assert.equal(log.opened, "/?room=new-room&demoRun=new-run");
});

test("if a new run cannot be started the caller hears about it and nothing opens", async () => {
  const { log, options } = standupHarness({ room: { meeting: { mode: "facilitator" }, messages: [] }, failCreate: true });
  await assert.rejects(openStandupRoom(options), /offline/);
  assert.equal(log.opened, undefined);
});
