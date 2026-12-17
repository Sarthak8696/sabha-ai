import assert from "node:assert/strict";
import test from "node:test";

import {
  EXAMPLE_REQUEST, STEPS, advance, currentStep, dismiss, forCall, onPage, onSignals, position, signalsFor, startOn,
} from "../sabha/web_assets/tour-flow.mjs";

const ids = state => state.step;
const at = (step, status = "active") => ({ status, step });

test("the tour walks a first-time visitor through the dashboard, then the meeting room, then back", () => {
  assert.deepEqual(STEPS.map(step => step.id), [
    "welcome", "blockers", "integrations", "connectors", "ask-open", "ask-question", "open-room",
    "join", "start-meeting", "your-update", "create-ticket", "ticket-card", "tickets-board", "done",
  ]);
  assert.equal(new Set(STEPS.map(step => step.id)).size, STEPS.length);
  for (const step of STEPS) {
    assert.ok(step.title && step.body, `${step.id} explains itself`);
    assert.ok(["admin", "room"].includes(step.page), `${step.id} belongs to a page`);
  }
  const boundaries = STEPS.flatMap((step, index) => STEPS[index + 1] && STEPS[index + 1].page !== step.page ? [step.id] : []);
  assert.deepEqual(boundaries, ["open-room", "tickets-board"]);
});

test("every step that waits for the visitor to act can also be skipped, and says what to do", () => {
  for (const step of STEPS.filter(item => item.advanceOn)) assert.ok(step.hint, `${step.id} says what to click or type`);
  assert.ok(STEPS.find(step => step.id === "create-ticket").example, "the ticket step offers an example to type");
  assert.match(EXAMPLE_REQUEST, /ticket/i);
});

test("starting on a page begins at that page's first step", () => {
  assert.deepEqual(startOn("admin"), at("welcome"));
  assert.deepEqual(startOn("room"), at("join"));
});

test("only an active step on the page being viewed is shown", () => {
  assert.equal(currentStep(at("blockers"), "admin").id, "blockers");
  assert.equal(currentStep(at("blockers"), "room"), null);
  assert.equal(currentStep(at("blockers", "dismissed"), "admin"), null);
  assert.equal(currentStep(at("done", "complete"), "admin"), null);
  assert.equal(currentStep(null, "admin"), null);
});

test("advancing moves one step and completes after the last", () => {
  assert.equal(ids(advance(at("welcome"))), "blockers");
  assert.deepEqual(advance(at("done")), { status: "complete", step: "done" });
  assert.deepEqual(advance(at("welcome", "dismissed")), at("welcome", "dismissed"));
});

test("dismissing keeps the place but stops showing steps", () => {
  assert.deepEqual(dismiss(at("connectors")), at("connectors", "dismissed"));
});

test("doing what a step asks advances it, and several finished steps advance together", () => {
  assert.equal(ids(onSignals(at("integrations"), ["panel:integrations"])), "connectors");
  assert.equal(ids(onSignals(at("integrations"), ["panel:ask"])), "integrations");
  assert.equal(ids(onSignals(at("welcome"), ["panel:integrations", "joined", "action"])), "welcome");
  assert.equal(ids(onSignals(at("join"), ["joined", "meeting-started"])), "your-update");
  assert.equal(ids(onSignals(at("join"), ["joined", "meeting-started", "message-sent", "action"])), "ticket-card");
  assert.deepEqual(onSignals(at("join", "dismissed"), ["joined"]), at("join", "dismissed"));
  assert.deepEqual(onSignals(at("join"), []), at("join"));
});

test("arriving on the next page continues the tour, and any other page leaves it paused", () => {
  assert.equal(ids(onPage(at("open-room"), "room")), "join");
  assert.equal(ids(onPage(at("tickets-board"), "admin")), "done");
  assert.equal(ids(onPage(at("connectors"), "room")), "connectors");
  assert.equal(ids(onPage(at("join"), "room")), "join");
  assert.deepEqual(onPage(at("open-room", "dismissed"), "room"), at("open-room", "dismissed"));
});

test("progress counts steps from one", () => {
  assert.deepEqual(position(at("welcome")), { number: 1, total: 14 });
  assert.deepEqual(position(at("done")), { number: 14, total: 14 });
});

test("the dashboard reports which panel is open and whether a question was answered", () => {
  assert.deepEqual(signalsFor("admin", { hash: "#integrations" }), ["panel:integrations"]);
  assert.deepEqual(signalsFor("admin", { hash: "#ask", askAnswered: true }), ["panel:ask", "ask-answered"]);
  assert.deepEqual(signalsFor("admin", { hash: "", askAnswered: false }), []);
});

test("the room reports joining, starting, speaking and acting from its own state", () => {
  const room = {
    meeting: { mode: "facilitator" },
    messages: [{ participant_id: "maya", source: "teammate" }, { participant_id: "alex", source: "chat" }],
    actions: [{ payload: { key: "REL-300" } }],
  };
  assert.deepEqual(signalsFor("room", { room, visitor: "alex" }), ["joined", "meeting-started", "message-sent", "action"]);
  assert.deepEqual(signalsFor("room", { room: { messages: [], actions: [], meeting: null }, visitor: "alex" }), ["joined"]);
  assert.deepEqual(signalsFor("room", { room, visitor: undefined }), []);
  assert.deepEqual(signalsFor("room", { room: undefined, visitor: "alex" }), ["joined"]);
  assert.deepEqual(signalsFor("room", { room: { messages: [], actions: [{ payload: {} }] }, visitor: "alex" }), ["joined"]);
});

test("the step that points at Open demo room first returns the visitor to the dashboard", () => {
  // The Ask view is full screen and has no Open demo room button, so the step cannot rely on where the visitor is.
  const step = STEPS.find(item => item.id === "open-room");
  assert.equal(step.target, ".demo-room-link");
  assert.equal(step.goto, "#overview");
});

test("the last step points at the newest ticket and the ticket step does not promise one tracker", () => {
  // The board lists newest first, and the model chooses between Jira and GitLab from the request.
  assert.equal(STEPS.find(item => item.id === "done").target, "#recent-ticket-list > li:first-child");
  const create = STEPS.find(item => item.id === "create-ticket");
  assert.match(create.body, /Jira or GitLab/);
});

test("steps that point into the sidebar say how to reach it when the sidebar is behind the phone menu", () => {
  const sidebar = STEPS.filter(step => step.target?.startsWith("a[data-panel="));
  assert.deepEqual(sidebar.map(step => step.id), ["integrations", "ask-open"]);
  for (const step of sidebar) {
    assert.equal(step.fallback?.target, "#menu-toggle", `${step.id} falls back to the menu button`);
    assert.match(step.fallback.hint, /^Open the menu, then select /);
  }
});

test("in a live call the room steps point at the mic and the Chat button, and nothing else about the flow changes", () => {
  const roomSteps = STEPS.filter(step => step.page === "room");
  const changed = roomSteps.filter(step => step.live).map(step => step.id);
  assert.deepEqual(changed, ["start-meeting", "your-update", "create-ticket", "ticket-card"]);
  for (const id of changed) {
    const typed = STEPS.find(step => step.id === id);
    const live = forCall(typed, true);
    assert.equal(live.id, typed.id);
    assert.equal(live.advanceOn, typed.advanceOn, `${id} still finishes on the same thing the visitor does`);
    assert.notEqual(live.target, typed.target, `${id} points somewhere else in a live call`);
    assert.ok(!live.target.includes("#composer") && !live.target.includes("#transcript"), `${id} does not point into the closed Chat panel`);
    assert.equal(forCall(typed, false), typed);
  }
  const ask = forCall(STEPS.find(step => step.id === "create-ticket"), true);
  assert.equal(ask.example, undefined);                                // there is no box to type into
  assert.ok(ask.body.includes(EXAMPLE_REQUEST), "the live step says the sentence to say");
  assert.equal(forCall(STEPS.find(step => step.id === "welcome"), true).title, "Welcome to Sabha AI");
  assert.equal(forCall(null, true), null);
});
