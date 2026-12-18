import assert from "node:assert/strict";
import test from "node:test";

import {
  MAX_TOOL_CALLS, RealtimeConversation, createCall, startRealtimeSession, toolCalls,
} from "../sabha/web_assets/realtime-voice.mjs";

const call = (id, name, args) => ({ type: "function_call", call_id: id, name, arguments: JSON.stringify(args) });
const done = (...output) => ({ type: "response.done", response: { id: "r", status: "completed", output } });
const source = id => ({ id, key: id.toUpperCase(), title: `Ticket ${id}` });

function conversation(tools = async () => ({ result: { records: [] }, sources: [] })) {
  const sent = [];
  const seen = [];
  const handlers = Object.fromEntries(["onTurn", "onUserText", "onAnswer", "onSources", "onError", "onActivity"].map(
    name => [name, (...args) => seen.push([name, ...args])]));
  const talk = new RealtimeConversation({ send: event => sent.push(event), callTool: tools, handlers });
  return { talk, sent, seen, names: () => seen.map(([name]) => name) };
}

test("function calls are read out of a finished response and nothing else is", () => {
  const event = done({ type: "message" }, call("c1", "search_workspace", { query: "checkout" }), call("c2", "read_workspace_records", { ids: ["a"] }));
  assert.deepEqual(toolCalls(event), [
    { callId: "c1", name: "search_workspace", arguments: { query: "checkout" } },
    { callId: "c2", name: "read_workspace_records", arguments: { ids: ["a"] } },
  ]);
  assert.deepEqual(toolCalls({ type: "response.created" }), []);
  assert.deepEqual(toolCalls(done({ type: "function_call", call_id: "c3", name: "x", arguments: "{oops" }))[0].arguments, null);
});

test("every call in one response is answered before the model is asked to continue", async () => {
  const ran = [];
  const { talk, sent } = conversation(async (name, args) => {
    ran.push([name, args]);
    return { result: { records: [name] }, sources: [] };
  });
  await talk.handle(done(call("c1", "search_workspace", { query: "a" }), call("c2", "read_workspace_records", { ids: ["x"] })));
  assert.deepEqual(ran, [["search_workspace", { query: "a" }], ["read_workspace_records", { ids: ["x"] }]]);
  assert.deepEqual(sent.map(event => event.type), ["conversation.item.create", "conversation.item.create", "response.create"]);
  assert.deepEqual(sent[0].item, { type: "function_call_output", call_id: "c1", output: JSON.stringify({ records: ["search_workspace"] }) });
  assert.equal(sent[1].item.call_id, "c2");
});

test("a tool that fails is reported to the model as an error instead of stopping the conversation", async () => {
  const { talk, sent, seen } = conversation(async () => { throw new Error("The demo has reached today’s voice limit."); });
  await talk.handle(done(call("c1", "search_workspace", { query: "a" })));
  assert.equal(JSON.parse(sent[0].item.output).error.includes("couldn’t read"), true);
  assert.equal(sent.at(-1).type, "response.create");
  assert.deepEqual(seen.filter(([name]) => name === "onError"), []);
});

test("an unreadable or unknown call is refused without reaching the server", async () => {
  const ran = [];
  const { talk, sent } = conversation(async (...args) => { ran.push(args); return { result: {}, sources: [] }; });
  await talk.handle(done({ type: "function_call", call_id: "c1", name: "search_workspace", arguments: "{oops" },
    call("c2", "delete_everything", {})));
  assert.deepEqual(ran, []);
  assert.equal(sent.filter(event => event.type === "conversation.item.create").length, 2);
});

test("a session stops calling tools after a fixed number of calls", async () => {
  const ran = [];
  const { talk, sent } = conversation(async (...args) => { ran.push(args); return { result: {}, sources: [] }; });
  for (let index = 0; index < MAX_TOOL_CALLS + 3; index += 1) {
    await talk.handle(done(call(`c${index}`, "search_workspace", { query: "a" })));
  }
  assert.equal(ran.length, MAX_TOOL_CALLS);
  assert.match(JSON.parse(sent.filter(event => event.item).at(-1).item.output).error, /enough/);
});

test("one spoken exchange becomes one turn with the question, the answer and what was retrieved", async () => {
  const { talk, seen } = conversation(async () => ({ result: {}, sources: [source("a"), source("b")] }));
  await talk.handle({ type: "input_audio_buffer.speech_started" });
  await talk.handle({ type: "input_audio_buffer.committed", item_id: "u1" });
  await talk.handle({ type: "response.created", response: { id: "r1" } });
  await talk.handle({ type: "conversation.item.input_audio_transcription.completed", item_id: "u1", transcript: " What blocks checkout? " });
  await talk.handle({ type: "response.output_audio_transcript.delta", response_id: "r1", delta: "Let me " });
  await talk.handle({ type: "response.output_audio_transcript.done", response_id: "r1", transcript: "Let me check." });
  await talk.handle({ type: "response.done", response: { id: "r1", status: "completed", output: [call("c1", "search_workspace", { query: "checkout" })] } });
  await talk.handle({ type: "response.created", response: { id: "r2" } });
  await talk.handle({ type: "response.output_audio_transcript.done", response_id: "r2", transcript: "REL-218 is waiting on legal." });
  await talk.handle({ type: "response.done", response: { id: "r2", status: "completed", output: [{ type: "message" }] } });
  assert.deepEqual(seen.filter(([name]) => name === "onTurn"), [["onTurn", 1]]);
  assert.deepEqual(seen.find(([name]) => name === "onUserText"), ["onUserText", 1, "What blocks checkout?"]);
  const answers = seen.filter(([name]) => name === "onAnswer");
  assert.deepEqual(answers.at(-1), ["onAnswer", 1, "Let me check. REL-218 is waiting on legal.", true]);
  assert.equal(answers.filter(([, , , final]) => final).length, 1);
  assert.deepEqual(seen.filter(([name]) => name === "onSources").at(-1), ["onSources", 1, [source("a"), source("b")]]);
});

test("a question transcribed after the answer has started still lands on its own turn", async () => {
  const { talk, seen } = conversation();
  await talk.handle({ type: "input_audio_buffer.speech_started" });
  await talk.handle({ type: "input_audio_buffer.committed", item_id: "u1" });
  await talk.handle({ type: "response.created", response: { id: "r1" } });
  await talk.handle({ type: "response.output_audio_transcript.done", response_id: "r1", transcript: "Hello." });
  await talk.handle({ type: "response.done", response: { id: "r1", status: "completed", output: [{ type: "message" }] } });
  await talk.handle({ type: "conversation.item.input_audio_transcription.completed", item_id: "u1", transcript: "Hi" });
  assert.deepEqual(seen.find(([name]) => name === "onUserText"), ["onUserText", 1, "Hi"]);
});

test("interrupting closes the old turn as interrupted and starts a new one, but a pause does not", async () => {
  const { talk, seen } = conversation();
  await talk.handle({ type: "input_audio_buffer.speech_started" });
  await talk.handle({ type: "input_audio_buffer.speech_started" });   // the speaker paused and carried on
  assert.deepEqual(seen.filter(([name]) => name === "onTurn"), [["onTurn", 1]]);
  await talk.handle({ type: "response.created", response: { id: "r1" } });
  await talk.handle({ type: "response.output_audio_transcript.delta", response_id: "r1", delta: "Checkout is" });
  await talk.handle({ type: "input_audio_buffer.speech_started" });   // barge-in
  assert.deepEqual(seen.filter(([name]) => name === "onTurn"), [["onTurn", 1], ["onTurn", 2]]);
  assert.deepEqual(seen.filter(([name]) => name === "onAnswer").at(-1), ["onAnswer", 1, "Checkout is", true, true]);
});

test("a provider error is surfaced once as a plain message", async () => {
  const { talk, seen } = conversation();
  await talk.handle({ type: "error", error: { message: "secret detail", code: "x" } });
  const [, error] = seen.find(([name]) => name === "onError");
  assert.match(error.message, /Live voice/);
  assert.doesNotMatch(error.message, /secret/);
});

// ---- the session: handshake, data channel, limits

function browser({ answer = "v=0\r\nanswer", status = 200, headers = { "X-Sabha-Realtime-Seconds": "120" }, mic } = {}) {
  const log = { fetches: [], tracks: [], stopped: 0, closed: 0, timers: [], channel: null, peer: null };
  const channel = {
    sent: [], listeners: {}, readyState: "connecting", closed: false,
    addEventListener(type, listener) { this.listeners[type] = listener; },
    send(text) { this.sent.push(JSON.parse(text)); },
    close() { this.closed = true; },
    emit(type, event) { return this.listeners[type]?.(event); },
  };
  log.channel = channel;
  class Peer {
    constructor() { log.peer = this; this.listeners = {}; }
    addTrack(track, stream) { log.tracks.push([track, stream]); }
    createDataChannel(name) { log.channelName = name; return channel; }
    async createOffer() { return { type: "offer", sdp: "v=0\r\noffer" }; }
    async setLocalDescription(description) { this.local = description; }
    async setRemoteDescription(description) { this.remote = description; }
    addEventListener(type, listener) { this.listeners[type] = listener; }
    close() { log.closed += 1; }
  }
  const track = { enabled: true, stop() { log.stopped += 1; } };
  const stream = { getTracks: () => [track] };
  const dependencies = {
    RTCPeerConnection: Peer,
    getUserMedia: mic ?? (async () => stream),
    fetch: async (url, options) => {
      log.fetches.push([url, options]);
      if (url.endsWith("/realtime")) {
        return new Response(status === 200 ? answer : JSON.stringify({ detail: "This demo run has used all 3 of its realtime voice sessions." }),
          { status, headers: status === 200 ? { ...headers, "Content-Type": "application/sdp" } : { "X-Sabha-Limit": "run", "Content-Type": "application/json" } });
      }
      return Response.json({ result: { records: [{ id: "a" }] }, sources: [source("a")] });
    },
    setTimeout: (action, ms) => { log.timers.push([action, ms]); return log.timers.length; },
    clearTimeout: () => {},
    audio: {},
  };
  return { log, dependencies, track };
}

const handlers = () => {
  const seen = [];
  return {
    seen,
    ...Object.fromEntries(["onState", "onTurn", "onUserText", "onAnswer", "onSources", "onError", "onEnded"].map(
      name => [name, (...args) => seen.push([name, ...args])])),
  };
};

test("starting a session sends the browsers offer to our server and applies the answer", async () => {
  const { log, dependencies } = browser();
  const events = handlers();
  const session = await startRealtimeSession({ base: "/api/demos/run", handlers: events, ...dependencies });
  const [url, options] = log.fetches[0];
  assert.equal(url, "/api/demos/run/realtime");
  assert.equal(options.method, "POST");
  assert.equal(options.headers["Content-Type"], "application/sdp");
  assert.equal(options.body, "v=0\r\noffer");
  assert.deepEqual(log.peer.remote, { type: "answer", sdp: "v=0\r\nanswer" });
  assert.equal(log.tracks.length, 1);
  assert.equal(log.channelName, "oai-events");
  assert.deepEqual(log.timers[0][1], 120_000);
  log.channel.emit("open");
  assert.deepEqual(events.seen.at(-1), ["onState", "live"]);
  session.stop();
});

test("the model asks for a workspace fact and the browser answers through our run-scoped endpoint", async () => {
  const { log, dependencies } = browser();
  const events = handlers();
  await startRealtimeSession({ base: "/api/demos/run", handlers: events, ...dependencies });
  await log.channel.emit("message", { data: JSON.stringify(done(call("c1", "search_workspace", { query: "checkout" }))) });
  const [url, options] = log.fetches.at(-1);
  assert.equal(url, "/api/demos/run/realtime/tools/search_workspace");
  assert.deepEqual(JSON.parse(options.body), { arguments: { query: "checkout" } });
  assert.deepEqual(log.channel.sent.map(event => event.type), ["conversation.item.create", "response.create"]);
});

test("a refused session reports why, tells the page which limit, and releases the microphone", async () => {
  const { log, dependencies } = browser({ status: 429 });
  await assert.rejects(startRealtimeSession({ base: "/api/demos/run", handlers: handlers(), ...dependencies }),
    error => error.limit === "run" && /realtime voice sessions/.test(error.message));
  assert.equal(log.stopped, 1);
  assert.equal(log.closed, 1);
});

test("a blocked microphone is explained and nothing is sent to the server", async () => {
  const { log, dependencies } = browser({ mic: async () => { throw Object.assign(new Error("denied"), { name: "NotAllowedError" }); } });
  await assert.rejects(startRealtimeSession({ base: "/api/demos/run", handlers: handlers(), ...dependencies }), /Microphone access/);
  assert.deepEqual(log.fetches, []);
});

test("a session ends itself when its time is up, and stopping twice does nothing more", async () => {
  const { log, dependencies } = browser({ headers: { "X-Sabha-Realtime-Seconds": "45" } });
  const events = handlers();
  const session = await startRealtimeSession({ base: "/api/demos/run", handlers: events, ...dependencies });
  assert.equal(log.timers[0][1], 45_000);
  log.timers[0][0]();
  assert.deepEqual(events.seen.filter(([name]) => name === "onEnded"), [["onEnded", "time"]]);
  assert.deepEqual([log.stopped, log.closed, log.channel.closed], [1, 1, true]);
  session.stop();
  assert.deepEqual([log.stopped, log.closed], [1, 1]);
  assert.equal(events.seen.filter(([name]) => name === "onEnded").length, 1);
});

test("losing the connection ends the session and says so", async () => {
  const { log, dependencies } = browser();
  const events = handlers();
  await startRealtimeSession({ base: "/api/demos/run", handlers: events, ...dependencies });
  log.peer.connectionState = "failed";
  log.peer.listeners.connectionstatechange();
  assert.deepEqual(events.seen.filter(([name]) => name === "onEnded"), [["onEnded", "lost"]]);
});

test("a late event from a session that already ended changes nothing on the page", async () => {
  const { log, dependencies } = browser();
  const events = handlers();
  const session = await startRealtimeSession({ base: "/api/demos/run", handlers: events, ...dependencies });
  session.stop();
  const before = events.seen.length;
  log.channel.emit("open");
  await log.channel.emit("message", { data: JSON.stringify({ type: "input_audio_buffer.speech_started" }) });
  assert.equal(events.seen.length, before);
});

function activity(seen) {
  return seen.filter(([name]) => name === "onActivity").map(([, state]) => state);
}

test("the conversation says whether it is listening, thinking or speaking, once per change", async () => {
  const { talk, seen } = conversation();
  await talk.handle({ type: "input_audio_buffer.speech_started" });
  await talk.handle({ type: "input_audio_buffer.speech_started" });
  await talk.handle({ type: "input_audio_buffer.speech_stopped" });
  await talk.handle({ type: "response.created", response: { id: "r1" } });
  await talk.handle({ type: "response.output_audio_transcript.delta", response_id: "r1", delta: "Hi" });
  await talk.handle({ type: "response.output_audio_transcript.delta", response_id: "r1", delta: " there" });
  await talk.handle({ type: "output_audio_buffer.stopped" });
  assert.deepEqual(activity(seen), ["listening", "thinking", "speaking", "idle"]);
});

test("a tool lookup keeps it thinking, and interrupting while it speaks returns to listening for good", async () => {
  const { talk, seen } = conversation();
  await talk.handle({ type: "response.created", response: { id: "r1" } });
  await talk.handle({ type: "response.output_audio_transcript.delta", response_id: "r1", delta: "Let me check" });
  await talk.handle(done(call("c1", "search_workspace", { query: "a" })));
  assert.deepEqual(activity(seen).slice(-2), ["speaking", "thinking"]);
  await talk.handle({ type: "response.created", response: { id: "r2" } });
  await talk.handle({ type: "response.output_audio_transcript.delta", response_id: "r2", delta: "Done" });
  await talk.handle({ type: "input_audio_buffer.speech_started" });
  await talk.handle({ type: "output_audio_buffer.cleared" });   // arrives after the interruption began
  assert.equal(activity(seen).at(-1), "listening");
});

test("a reply that ends in a tool call is still speaking while its audio plays, and idle only once the audio has stopped", async () => {
  const { talk, seen } = conversation();
  await talk.handle({ type: "output_audio_buffer.started" });
  await talk.handle({ type: "response.created", response: { id: "r1" } });
  await talk.handle({ type: "response.output_audio_transcript.delta", response_id: "r1", delta: "Priya, you are up." });
  await talk.handle(done(call("c1", "search_workspace", { query: "a" })));   // generation is over, the audio is not
  assert.equal(activity(seen).at(-1), "speaking");
  await talk.handle({ type: "response.created", response: { id: "r2" } });
  await talk.handle({ type: "response.done", response: { id: "r2", status: "completed", output: [{ type: "message" }] } });
  assert.equal(activity(seen).at(-1), "speaking");   // a follow-up with no audio of its own must not end her turn early
  await talk.handle({ type: "output_audio_buffer.stopped" });
  assert.equal(activity(seen).at(-1), "idle");
});

test("without playback events, a finished answer returns to idle; with them, it waits for the audio to stop", async () => {
  const bare = conversation();
  await bare.talk.handle({ type: "response.created", response: { id: "r1" } });
  await bare.talk.handle({ type: "response.output_audio_transcript.delta", response_id: "r1", delta: "Hi" });
  await bare.talk.handle(done({ type: "message" }));
  assert.equal(activity(bare.seen).at(-1), "idle");

  const buffered = conversation();
  await buffered.talk.handle({ type: "output_audio_buffer.started" });
  await buffered.talk.handle({ type: "response.created", response: { id: "r1" } });
  await buffered.talk.handle({ type: "response.output_audio_transcript.delta", response_id: "r1", delta: "Hi" });
  await buffered.talk.handle({ type: "response.done", response: { id: "r1", status: "completed", output: [{ type: "message" }] } });
  assert.equal(activity(buffered.seen).at(-1), "speaking");
  await buffered.talk.handle({ type: "output_audio_buffer.stopped" });
  assert.equal(activity(buffered.seen).at(-1), "idle");
});

test("muting silences the microphone without ending the session, and the page learns the session length", async () => {
  const { log, dependencies, track } = browser({ headers: { "X-Sabha-Realtime-Seconds": "90" } });
  const events = handlers();
  const session = await startRealtimeSession({ base: "/api/demos/run", handlers: events, ...dependencies });
  assert.equal(session.seconds, 90);
  session.setMuted(true);
  assert.equal(track.enabled, false);
  session.setMuted(false);
  assert.equal(track.enabled, true);
  assert.deepEqual([log.closed, log.stopped], [0, 0]);
  assert.equal(events.seen.filter(([name]) => name === "onEnded").length, 0);
});

test("ending the session while a lookup is in flight reports no error and sends nothing afterwards", async () => {
  const { log, dependencies } = browser();
  const events = handlers();
  const inner = dependencies.fetch;
  let release;
  dependencies.fetch = (url, options) => (url.includes("/tools/")
    ? new Promise(resolve => { release = () => resolve(Response.json({ result: { records: [] }, sources: [] })); })
    : inner(url, options));
  const session = await startRealtimeSession({ base: "/api/demos/run", handlers: events, ...dependencies });
  const pending = log.channel.emit("message", { data: JSON.stringify(done(call("c1", "search_workspace", { query: "a" }))) });
  session.stop();
  release();
  await pending;
  assert.deepEqual(log.channel.sent, []);
  assert.deepEqual(events.seen.filter(([name]) => name === "onError"), []);
});

test("if the user interrupts during a lookup, the result is filed but the model is not told to continue", async () => {
  let release;
  const { talk, sent } = conversation(() => new Promise(resolve => { release = () => resolve({ result: { records: [] }, sources: [] }); }));
  await talk.handle({ type: "input_audio_buffer.speech_started" });
  await talk.handle({ type: "response.created", response: { id: "r1" } });
  const pending = talk.handle({ type: "response.done", response: { id: "r1", status: "completed", output: [call("c1", "search_workspace", { query: "a" })] } });
  await talk.handle({ type: "input_audio_buffer.speech_started" });
  release();
  await pending;
  assert.deepEqual(sent.map(event => event.type), ["conversation.item.create"]);
});

test("a cancelled or incomplete response never runs its lookups", async () => {
  const ran = [];
  const { talk, sent } = conversation(async (...args) => { ran.push(args); return { result: {}, sources: [] }; });
  for (const status of ["cancelled", "incomplete", "failed"]) {
    await talk.handle({ type: "response.done", response: { id: status, status, output: [call("c1", "search_workspace", { query: "a" })] } });
  }
  assert.deepEqual(ran, []);
  assert.deepEqual(sent, []);
});

function sessions() {
  const opened = [];
  const open = handlers => new Promise((resolve, reject) => {
    const session = { stopped: 0, muted: null, handlers, stop() { this.stopped += 1; }, setMuted(value) { this.muted = value; } };
    opened.push({ session, resolve: () => resolve(session), reject });
  });
  return { opened, open };
}

test("cancelling a connection that is still starting, then starting again, ends the first and keeps the second", async () => {
  const { opened, open } = sessions();
  const events = handlers();
  const call = createCall({ open, handlers: events });
  const first = call.start();
  call.stop();
  const second = call.start();
  opened[0].resolve();
  opened[1].resolve();
  await first;
  await second;
  assert.equal(opened[0].session.stopped, 1);
  assert.equal(opened[1].session.stopped, 0);
  assert.equal(call.active, true);
  opened[0].session.handlers.onEnded("stopped");   // the orphan ending must not disturb the live call
  assert.deepEqual(events.seen.filter(([name]) => name === "onEnded"), [["onEnded", "stopped"]]);   // only the cancellation
  call.stop();
  assert.equal(opened[1].session.stopped, 1);
});

test("a call can be muted and unmuted, ends cleanly, and can start again", async () => {
  const { opened, open } = sessions();
  const events = handlers();
  const call = createCall({ open, handlers: events });
  assert.equal(call.active, false);
  const started = call.start();
  opened[0].resolve();
  await started;
  call.setMuted(true);
  assert.equal(opened[0].session.muted, true);
  opened[0].session.handlers.onEnded("time");
  assert.equal(call.active, false);
  const again = call.start();
  opened[1].resolve();
  await again;
  assert.equal(call.active, true);
});

test("a failed start reports the failure once, and a cancelled start that fails reports nothing", async () => {
  const { opened, open } = sessions();
  const call = createCall({ open, handlers: handlers() });
  const failing = call.start();
  opened[0].reject(new Error("no mic"));
  await assert.rejects(failing, /no mic/);
  const cancelled = call.start();
  call.stop();
  opened[1].reject(new Error("late failure"));
  await cancelled;   // resolves quietly
});

// ---- a conversation built for another page: its own tools, words, and a model that is also spoken to

const tick = () => new Promise(resolve => setImmediate(resolve));

function talking(options = {}) {
  const sent = [];
  const seen = [];
  const timers = [];
  const handlers = Object.fromEntries(["onTurn", "onUserText", "onAnswer", "onSources", "onError", "onActivity", "onTool"].map(
    name => [name, (...args) => seen.push([name, ...args])]));
  const talk = new RealtimeConversation({
    send: event => sent.push(event), handlers, callTool: async () => ({ result: {}, sources: [] }),
    setTimeout: action => { timers.push(action); return timers.length; }, clearTimeout: () => {}, ...options,
  });
  return { talk, sent, seen, timers };
}

test("a conversation built for other tools runs any tool the server knows and apologises in its own words", async () => {
  const { talk, sent } = talking({
    tools: null, messages: { failed: "That didn’t work.", limit: "Enough." },
    callTool: async () => { throw new Error("The call has run out."); },
  });
  await talk.handle(done(call("c1", "standup_update", { update: "Done." })));
  assert.equal(JSON.parse(sent[0].item.output).error, "That didn’t work.");
  assert.equal(sent.at(-1).type, "response.create");
});

test("how many tools a conversation may call is up to whoever builds it", async () => {
  const ran = [];
  const { talk, sent } = talking({
    tools: null, maxToolCalls: 2, messages: { failed: "x", limit: "That’s enough tool calls for one call." },
    callTool: async name => { ran.push(name); return { result: { ok: true } }; },
  });
  for (let index = 0; index < 4; index += 1) await talk.handle(done(call(`c${index}`, "standup_update", {})));
  assert.equal(ran.length, 2);
  assert.equal(JSON.parse(sent.filter(event => event.item).at(-1).item.output).error, "That’s enough tool calls for one call.");
});

test("a tool call waits for what was just said to be transcribed, but never for long", async () => {
  const ran = [];
  const { talk, timers } = talking({ tools: null, transcriptWaitMs: 2500, callTool: async name => { ran.push(name); return { result: {} }; } });
  await talk.handle({ type: "input_audio_buffer.committed", item_id: "u1" });
  const first = talk.handle(done(call("c1", "standup_update", {})));
  await tick();
  assert.deepEqual(ran, []);                                           // the words have not arrived, so it waits
  await talk.handle({ type: "conversation.item.input_audio_transcription.completed", item_id: "u1", transcript: "Done." });
  await first;
  assert.deepEqual(ran, ["standup_update"]);

  await talk.handle({ type: "input_audio_buffer.committed", item_id: "u2" });
  const second = talk.handle(done(call("c2", "standup_update", {})));
  await tick();
  assert.equal(ran.length, 1);
  timers.at(-1)();                                                     // the transcript never came and time ran out
  await second;
  assert.equal(ran.length, 2);

  await talk.handle({ type: "input_audio_buffer.committed", item_id: "u3" });
  const third = talk.handle(done(call("c3", "standup_update", {})));
  await talk.handle({ type: "conversation.item.input_audio_transcription.failed", item_id: "u3" });   // failed counts as settled
  await third;
  assert.equal(ran.length, 3);
});

test("the page is told about each tool that ran, and what the page does first is awaited", async () => {
  const order = [];
  const { talk, seen } = talking({
    tools: null, beforeTool: async () => { await tick(); order.push("before"); },
    callTool: async name => { order.push(name); return { result: { current_speaker: "Priya" } }; },
  });
  await talk.handle(done(call("c1", "standup_update", { update: "Done." })));
  assert.deepEqual(order, ["before", "standup_update"]);
  assert.deepEqual(seen.find(([name]) => name === "onTool"), ["onTool", "standup_update", { current_speaker: "Priya" }]);
});

test("saying something to the model adds it as a message and asks for a reply, after the current reply if there is one", async () => {
  const { talk, sent } = talking();
  talk.say("Priya: I finished the dashboard.");
  assert.deepEqual(sent, [
    { type: "conversation.item.create", item: { type: "message", role: "user", content: [{ type: "input_text", text: "Priya: I finished the dashboard." }] } },
    { type: "response.create" },
  ]);
  sent.length = 0;
  await talk.handle({ type: "response.created", response: { id: "r1" } });
  talk.say("Lee: Same here.");
  assert.deepEqual(sent.map(event => event.type), ["conversation.item.create"]);   // a reply is under way
  await talk.handle({ type: "response.done", response: { id: "r1", status: "completed", output: [{ type: "message" }] } });
  assert.deepEqual(sent.map(event => event.type), ["conversation.item.create", "response.create"]);
  sent.length = 0;
  talk.say("Just so you know.", { respond: false });
  assert.deepEqual(sent.map(event => event.type), ["conversation.item.create"]);
});

test("a reply that is waiting is not asked for twice when the current reply ends in a tool call", async () => {
  const { talk, sent } = talking({ tools: null });
  await talk.handle({ type: "response.created", response: { id: "r1" } });
  talk.say("Lee: Same here.");
  sent.length = 0;
  await talk.handle({ type: "response.done", response: { id: "r1", status: "completed", output: [call("c1", "standup_update", {})] } });
  assert.deepEqual(sent.map(event => event.type), ["conversation.item.create", "response.create"]);
});

test("a session can use other endpoints, tells the page when the channel is open, and can be held quiet without losing mute", async () => {
  const { log, dependencies, track } = browser();
  const events = handlers();
  const session = await startRealtimeSession({
    base: "/api/demos/run", offerUrl: "/api/demos/run/room-live?participant_id=p1",
    toolUrl: name => `/api/demos/run/room-live/tools/${name}`,
    conversation: { tools: null }, handlers: events,
    ...dependencies, fetch: async (url, options) => { log.fetches.push([url, options]); return url.includes("/tools/")
      ? Response.json({ result: { ok: true } })
      : new Response("v=0\r\nanswer", { status: 200, headers: { "X-Sabha-Realtime-Seconds": "300" } }); },
  });
  assert.equal(log.fetches[0][0], "/api/demos/run/room-live?participant_id=p1");
  assert.equal(session.seconds, 300);
  assert.deepEqual(log.timers[0][1], 300_000);
  let open = false;
  session.opened.then(() => { open = true; });
  await tick();
  assert.equal(open, false);
  log.channel.emit("open");
  await tick();
  assert.equal(open, true);
  await log.channel.emit("message", { data: JSON.stringify(done(call("c1", "standup_update", { update: "x" }))) });
  assert.equal(log.fetches.at(-1)[0], "/api/demos/run/room-live/tools/standup_update");
  session.setHeld(true);
  assert.equal(track.enabled, false);
  session.setMuted(true);
  session.setHeld(false);
  assert.equal(track.enabled, false);                                  // still muted: being held did not unmute them
  session.setMuted(false);
  assert.equal(track.enabled, true);
  session.say("Priya: Done.");
  assert.equal(log.channel.sent.at(-1).type, "response.create");
  session.stop();
});

test("a session that ends before its channel opens rejects the page's wait instead of leaving it hanging", async () => {
  const { dependencies } = browser();
  const session = await startRealtimeSession({ base: "/api/demos/run", handlers: handlers(), ...dependencies });
  const waiting = assert.rejects(session.opened, /ended/);
  session.stop();
  await waiting;
});
