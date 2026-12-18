import assert from "node:assert/strict";
import test from "node:test";

import { LineRecorder, createRoomLive, readingPause } from "../sabha/web_assets/room-live.mjs";

const tick = () => new Promise(resolve => setImmediate(resolve));
const call = (id, name, args) => ({ type: "function_call", call_id: id, name, arguments: JSON.stringify(args) });
const done = (...output) => ({ type: "response.done", response: { id: "r1", status: "completed", output } });

// A browser, a server and a speech model that are all fakes: what the page sends is what the tests look at.
function setup({ open = () => Response.json({ event: "meeting_started: Maya is first to speak." }), silence = null, lines, tool } = {}) {
  const log = { fetches: [], timers: [], closed: 0, stopped: 0 };
  const channel = {
    sent: [], listeners: {},
    addEventListener(type, listener) { this.listeners[type] = listener; },
    send(text) { this.sent.push(JSON.parse(text)); },
    close() {},
    emit(type, event) { return this.listeners[type]?.(event); },
  };
  class Peer {
    addTrack() {}
    createDataChannel() { return channel; }
    async createOffer() { return { type: "offer", sdp: "v=0\r\noffer" }; }
    async setLocalDescription() {}
    async setRemoteDescription() {}
    addEventListener() {}
    close() { log.closed += 1; }
  }
  const track = { enabled: true, stop() { log.stopped += 1; } };
  const fetch = async (url, options) => {
    const path = new URL(url, "http://sabha.test").pathname;
    const body = typeof options.body === "string" && !options.body.startsWith("v=0") ? JSON.parse(options.body) : options.body;
    log.fetches.push({ url, path, body });
    if (path.endsWith("/room-live")) return new Response("v=0\r\nanswer", { status: 200, headers: { "X-Sabha-Realtime-Seconds": "300" } });
    if (path.endsWith("/open")) return open();
    if (path.endsWith("/lines")) return lines ? lines() : Response.json({ recorded: true });
    if (path.endsWith("/silence")) return Response.json({ event: silence });
    if (path.includes("/teammates/")) return Response.json({ event_id: body.event_id });
    return tool ? tool() : Response.json({ result: { current_speaker: "Priya" } });
  };
  let uuid = 0;
  const env = {
    RTCPeerConnection: Peer, getUserMedia: async () => ({ getTracks: () => [track] }), fetch, audio: {},
    setTimeout: (action, ms) => { log.timers.push([action, ms]); return log.timers.length; }, clearTimeout() {},
    randomUUID: () => `uuid-${++uuid}`,
  };
  const heard = { activity: [], captions: [], changes: 0, ended: [], saveErrors: [] };
  const live = createRoomLive({
    base: "/api/demos/run", participantId: "alex", name: "Alex", env,
    handlers: {
      onActivity: state => heard.activity.push(state), onCaption: caption => heard.captions.push(caption),
      onChange: () => { heard.changes += 1; }, onEnded: reason => heard.ended.push(reason),
      onSaveError: error => heard.saveErrors.push(error.message),
    },
  });
  const paths = () => log.fetches.map(entry => entry.path.replace("/api/demos/run/room-live", "") || "/");
  const posted = suffix => log.fetches.filter(entry => entry.path.endsWith(suffix)).map(entry => entry.body);
  const events = async list => { for (const event of list) await channel.emit("message", { data: JSON.stringify(event) }); };
  return { live, log, channel, track, heard, paths, posted, events, env };
}

async function connected(options) {
  const room = setup(options);
  const started = room.live.start({ presentIds: ["maya", "alex"] });
  await tick();
  room.channel.emit("open");
  await started;
  return room;
}

const speech = (item, words) => [
  { type: "input_audio_buffer.speech_started" }, { type: "input_audio_buffer.committed", item_id: item },
  { type: "input_audio_buffer.speech_stopped" },
  ...(words === undefined ? [] : [{ type: "conversation.item.input_audio_transcription.completed", item_id: item, transcript: words }]),
];

// ---- opening the call

test("starting the call connects to this person's call, opens the meeting on the server and tells the model what happened", async () => {
  const room = await connected();
  assert.equal(room.log.fetches[0].url, "/api/demos/run/room-live?participant_id=alex");
  assert.deepEqual(room.posted("/open"), [{ present_ids: ["maya", "alex"] }]);
  assert.deepEqual(room.channel.sent.map(event => event.type), ["conversation.item.create", "response.create"]);
  assert.equal(room.channel.sent[0].item.content[0].text, "meeting_started: Maya is first to speak.");
  assert.equal(room.live.active, true);
});

test("if the server will not open the meeting the call is ended and the person is told why", async () => {
  const room = setup({ open: () => Response.json({ detail: "Sabha AI stays silent in transcription mode." }, { status: 409 }) });
  const started = room.live.start({ presentIds: [] });
  await tick();
  room.channel.emit("open");
  await assert.rejects(started, /transcription mode/);
  assert.equal(room.live.active, false);
  assert.equal(room.log.closed, 1);
  assert.deepEqual(room.channel.sent, []);
});

test("hanging up while the call is still connecting is not an error", async () => {
  const room = setup();
  const started = room.live.start({ presentIds: [] });
  await tick();
  room.live.stop();
  await started;
  assert.equal(room.live.active, false);
  assert.deepEqual(room.posted("/open"), []);
});

// ---- what is said is kept

test("what the person says is saved as theirs, once, and silence is not saved", async () => {
  const room = await connected();
  await room.events([...speech("u1", "I finished the retry logic."), ...speech("u2", "   ")]);
  await tick();
  assert.deepEqual(room.posted("/lines"), [
    { participant_id: "alex", event_id: "uuid-1", text: "I finished the retry logic.", source: "microphone" }]);
  assert.deepEqual(room.heard.captions.at(-1), { speaker: "Alex", text: "I finished the retry logic.", final: true });
  assert.ok(room.heard.changes >= 1);
});

test("what Sabha says is saved after what was said to her, even when her answer finishes before the words are transcribed", async () => {
  const room = await connected();
  await room.events([
    ...speech("u1"), { type: "response.created", response: { id: "r1" } },
    { type: "response.output_audio_transcript.done", response_id: "r1", transcript: "Thanks, Alex." },
    done({ type: "message" }),
  ]);
  await tick();
  assert.deepEqual(room.posted("/lines"), []);                         // her line waits for the words it answers
  await room.events([{ type: "conversation.item.input_audio_transcription.completed", item_id: "u1", transcript: "Hello all." }]);
  await tick();
  assert.deepEqual(room.posted("/lines").map(line => [line.source, line.text]),
    [["microphone", "Hello all."], ["agent", "Thanks, Alex."]]);
  assert.equal(room.posted("/lines")[1].participant_id, null);
});

test("Sabha's captions follow her words as she speaks them", async () => {
  const room = await connected();
  await room.events([
    { type: "response.created", response: { id: "r1" } },
    { type: "response.output_audio_transcript.delta", response_id: "r1", delta: "Welcome, " },
    { type: "response.output_audio_transcript.delta", response_id: "r1", delta: "everyone." },
    done({ type: "message" }),
  ]);
  assert.deepEqual(room.heard.captions.map(caption => [caption.speaker, caption.text, caption.final]),
    [["Sabha AI", "Welcome,", false], ["Sabha AI", "Welcome, everyone.", false], ["Sabha AI", "Welcome, everyone.", true]]);
});

// ---- running the standup

test("a tool call goes to the room only after the words before it were heard and saved", async () => {
  const room = await connected();
  await room.events([...speech("u1"), { type: "response.created", response: { id: "r1" } }]);
  const calling = room.events([done(call("c1", "standup_update", { update: "Retry logic is done." }))]);
  await tick();
  assert.deepEqual(room.paths().slice(2), []);                         // nothing yet: the words have not arrived
  await room.events([{ type: "conversation.item.input_audio_transcription.completed", item_id: "u1", transcript: "Retry logic is done." }]);
  await calling;
  assert.deepEqual(room.paths().slice(2), ["/lines", "/tools/standup_update"]);
  assert.deepEqual(room.posted("/tools/standup_update"), [{ arguments: { update: "Retry logic is done." } }]);
  assert.equal(room.channel.sent.at(-1).type, "response.create");
  assert.ok(room.heard.changes >= 2);                                  // the page learns the standup moved on
});

test("a tool the server refuses is reported to the model, which carries on, and the call stays up", async () => {
  const room = await connected({ tool: () => Response.json({ detail: "This live call has reached its limit." }, { status: 429 }) });
  await room.events([...speech("u1", "Done."), { type: "response.created", response: { id: "r1" } },
    done(call("c1", "standup_update", { update: "Done." }))]);
  const output = room.channel.sent.find(event => event.item?.type === "function_call_output");
  assert.match(JSON.parse(output.item.output).error, /didn’t work/);
  assert.equal(room.channel.sent.at(-1).type, "response.create");
  assert.equal(room.live.active, true);
});

// ---- teammates and the quiet room

test("a teammate's line is asked for only after everything before it was saved, and a person's reading time is respected", async () => {
  const order = [];
  const room = await connected({ lines: async () => {   // saving takes a moment, as it does for real
    await new Promise(resolve => setTimeout(resolve, 15));
    order.push("saved");
    return Response.json({ recorded: true });
  } });
  const fetch = room.env.fetch;
  room.env.fetch = (url, options) => { if (url.includes("/teammates/")) order.push("asked"); return fetch(url, options); };
  await room.events([
    { type: "response.created", response: { id: "r1" } },
    { type: "response.output_audio_transcript.done", response_id: "r1", transcript: "Priya, go ahead." },
    done({ type: "message" }),
  ]);
  const eventId = await room.live.teammateLine("priya", "event-9");
  assert.equal(eventId, "event-9");
  assert.deepEqual(order, ["saved", "asked"]);
  assert.deepEqual(room.paths().slice(2), ["/lines", "/teammates/priya/line"]);
  assert.deepEqual(room.posted("/teammates/priya/line"), [{ event_id: "event-9" }]);

  const before = room.channel.sent.length;
  const hearing = room.live.hear("Priya", "I shipped the dashboard and nothing blocks me.");
  await tick();
  assert.equal(room.channel.sent.length, before);                      // she is still being read
  const [pause, ms] = room.log.timers.at(-1);
  assert.equal(ms, readingPause("I shipped the dashboard and nothing blocks me."));
  pause();
  await hearing;
  assert.equal(room.channel.sent.at(-2).item.content[0].text, "Priya: I shipped the dashboard and nothing blocks me.");
  assert.equal(room.channel.sent.at(-1).type, "response.create");
  assert.deepEqual(room.heard.captions.at(-1), { speaker: "Priya", text: "I shipped the dashboard and nothing blocks me.", final: true });
});

test("a teammate who was already heard aloud is told to Sabha at once, with no reading time", async () => {
  const room = await connected();
  await room.live.hear("Priya", "Shipped it.", { read: false });
  assert.equal(room.log.timers.some(([, ms]) => ms === readingPause("Shipped it.")), false);
  assert.equal(room.channel.sent.at(-2).item.content[0].text, "Priya: Shipped it.");
  assert.equal(room.channel.sent.at(-1).type, "response.create");
});

test("the model counts as busy from the moment it is told something until it starts to answer, or a few seconds go by", async () => {
  const room = await connected();                                       // the opening event was just said
  assert.equal(room.live.activity, "thinking");
  const [giveUp, ms] = room.log.timers.at(-1);
  assert.equal(ms, 3000);
  giveUp();                                                             // it never answered
  assert.equal(room.live.activity, "idle");
  assert.equal(room.heard.activity.at(-1), "idle");                     // the page is told, so it can carry on

  await room.live.typed("Hello?");
  assert.equal(room.live.activity, "thinking");
  await room.events([{ type: "response.created", response: { id: "r1" } }]);
  await room.events([done({ type: "message" })]);
  assert.equal(room.live.activity, "idle");                             // answered: nothing is being waited for any more

  await room.live.hear("Priya", "Done.", { read: false });
  await room.events([{ type: "response.created", response: { id: "r2" } }, { type: "response.output_audio_transcript.delta", response_id: "r2", delta: "Thanks." }]);
  assert.equal(room.live.activity, "speaking");
});

test("a teammate is let through only once the call is idle, so nobody talks over Sabha", async () => {
  const room = await connected();
  room.log.timers.at(-1)[0]();                                           // the opening was never answered: not waiting
  await room.live.whenIdle();                                            // idle already: no wait at all

  await room.events([{ type: "response.created", response: { id: "r1" } }, { type: "response.output_audio_transcript.delta", response_id: "r1", delta: "Welcome." }]);
  assert.equal(room.live.activity, "speaking");
  let released = false;
  const waiting = room.live.whenIdle().then(() => { released = true; });
  await tick();
  assert.equal(released, false);                                         // she is still talking
  await room.events([{ type: "output_audio_buffer.stopped" }]);
  await waiting;
  assert.equal(released, true);
});

test("waiting for the call to be idle gives up after a while, and ends when the call does", async () => {
  const room = await connected();
  await room.events([{ type: "response.created", response: { id: "r1" } }, { type: "response.output_audio_transcript.delta", response_id: "r1", delta: "Welcome." }]);
  let released = 0;
  const first = room.live.whenIdle().then(() => { released += 1; });
  const [giveUp, ms] = room.log.timers.at(-1);
  assert.equal(ms, 15000);
  giveUp();                                                              // she never stops: the teammate goes ahead
  await first;
  assert.equal(released, 1);

  const second = room.live.whenIdle().then(() => { released += 1; });
  room.live.stop();                                                      // hanging up releases whoever is waiting
  await second;
  assert.equal(released, 2);
});

test("a call that ends while a teammate is being read says nothing to a model that is gone", async () => {
  const room = await connected();
  const hearing = room.live.hear("Priya", "Done.");
  await tick();
  room.live.stop();
  room.log.timers.at(-1)[0]();
  await hearing;
  assert.equal(room.channel.sent.some(event => event.item?.content?.[0]?.text === "Priya: Done."), false);
});

test("a quiet room tells the model what the server did about it, and says nothing when nothing happened", async () => {
  const quiet = await connected({ silence: "quiet_timeout: Alex did not respond, so the round moved on to Priya." });
  const event = await quiet.live.quiet(14);
  assert.deepEqual(quiet.posted("/silence"), [{ after_position: 14 }]);
  assert.equal(event.startsWith("quiet_timeout"), true);
  assert.equal(quiet.channel.sent.at(-2).item.content[0].text, event);
  const calm = await connected({ silence: null });
  const before = calm.channel.sent.length;
  assert.equal(await calm.live.quiet(14), null);
  assert.equal(calm.channel.sent.length, before);
});

test("a typed message is saved as the person's and then said to the model; if it cannot be saved the model is not told", async () => {
  const room = await connected();
  await room.live.typed("Please create a Jira ticket for the login bug.");
  assert.deepEqual(room.posted("/lines").at(-1), {
    participant_id: "alex", event_id: "uuid-1", text: "Please create a Jira ticket for the login bug.", source: "chat" });
  assert.equal(room.channel.sent.at(-2).item.content[0].text, "Alex: Please create a Jira ticket for the login bug.");

  const failing = await connected({ lines: () => Response.json({ detail: "Start the live call first." }, { status: 409 }) });
  const before = failing.channel.sent.length;
  await assert.rejects(failing.live.typed("Hello?"), /Start the live call first/);
  assert.equal(failing.channel.sent.length, before);
});

test("a line that cannot be saved is reported once and does not stop the ones after it", async () => {
  let attempts = 0;
  const room = await connected({ lines: () => (++attempts === 1 ? Response.json({ detail: "busy" }, { status: 500 }) : Response.json({ recorded: true })) });
  await room.events([...speech("u1", "First thing."), ...speech("u2", "Second thing.")]);
  await tick();
  await tick();
  assert.deepEqual(room.heard.saveErrors, ["busy"]);
  assert.deepEqual(room.posted("/lines").map(line => line.text), ["First thing.", "Second thing."]);
});

// ---- the call itself

test("the call can be muted, held quiet while a teammate is heard, and ends by itself when its time is up", async () => {
  const room = await connected();
  const limit = room.log.timers.find(([, ms]) => ms === 300_000);
  assert.ok(limit, "the call ends when its time is up");
  room.live.setMuted(true);
  assert.equal(room.live.muted, true);
  assert.equal(room.track.enabled, false);
  room.live.setHeld(true);
  room.live.setHeld(false);
  assert.equal(room.track.enabled, false);
  room.live.setMuted(false);
  assert.equal(room.track.enabled, true);
  await room.events([{ type: "input_audio_buffer.speech_started" }]);
  assert.equal(room.live.activity, "listening");
  limit[0]();
  assert.deepEqual(room.heard.ended, ["time"]);
  assert.equal(room.live.active, false);
  assert.equal(room.live.activity, "idle");
});

// ---- the order lines are saved in

test("lines are saved one at a time in the order they were added, and a failure reaches the caller but not the next line", async () => {
  const seen = [];
  const errors = [];
  const recorder = new LineRecorder({ onError: error => errors.push(error.message) });
  const slow = recorder.add(async () => { await tick(); seen.push("first"); });
  const broken = recorder.add(async () => { seen.push("second"); throw new Error("nope"); });
  const last = recorder.add(async () => { seen.push("third"); });
  await assert.rejects(broken, /nope/);
  await Promise.all([slow, last]);
  await recorder.drain();
  assert.deepEqual(seen, ["first", "second", "third"]);
  assert.deepEqual(errors, ["nope"]);
});

test("the time to read a line grows with its length but never makes the meeting wait for long", () => {
  assert.equal(readingPause("Done."), 800 + 260);
  assert.ok(readingPause("a few more words in this one") > readingPause("Done."));
  assert.equal(readingPause("word ".repeat(500)), 6000);
  assert.equal(readingPause(""), 800);
});
