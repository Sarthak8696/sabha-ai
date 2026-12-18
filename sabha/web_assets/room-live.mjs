// The meeting room's live call. Sabha AI is the facilitator on a speech-to-speech call, and she runs the standup
// by calling the room's own tools. Nothing here touches the page: room.js shows what this reports and tells it what
// the room is doing. What this owns is the part that has to be right in order:
//   - everything said is saved on the server as it is heard, because a tool call is about whoever spoke last;
//   - Sabha's line is saved after the words it answers, even if she finishes before they are transcribed;
//   - a teammate is asked to speak only after everything before it is saved, and Sabha is told what they said.

import { createCall, startRealtimeSession } from "./realtime-voice.mjs";

const TOOL_LIMIT = 40;           // per call; the server holds its own, higher, limit
const TRANSCRIPT_WAIT_MS = 2500; // how long a tool call waits for the words that led to it
const ANSWER_WAIT_MS = 1500;     // how long Sabha's saved line waits for the words it answers
const REPLY_WAIT_MS = 3000;      // how long the model counts as about to answer after it was told something
const IDLE_WAIT_MS = 15000;      // how long a teammate waits for Sabha to stop talking before going ahead anyway
const AGENT = "Sabha AI";
const MESSAGES = {
  failed: "That didn’t work just now. Tell them so in one short sentence and carry on.",
  limit: "That is all the tool calls this call allows. Tell them so in one short sentence.",
};

// How long a line stays on screen before Sabha reacts to it. Teammates have no voice, so this is reading time.
export function readingPause(text) {
  const words = String(text).trim().split(/\s+/).filter(Boolean).length;
  return Math.min(6000, 800 + words * 260);
}

// Saves one thing at a time, in order. A failure reaches whoever added it and is reported, but never stops the next.
export class LineRecorder {
  constructor({ onError } = {}) {
    this.onError = onError;
    this.tail = Promise.resolve();
  }

  add(task) {
    const result = this.tail.then(task);
    this.tail = result.catch(error => this.onError?.(error));
    return result;
  }

  drain() {
    return this.tail;
  }
}

async function send(env, url, body) {
  const response = await env.fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw Object.assign(new Error(typeof data.detail === "string" ? data.detail : "Sabha AI couldn’t complete that. Try again."),
      { status: response.status });
  }
  return data;
}

const pause = (env, ms) => new Promise(resolve => env.setTimeout(resolve, ms));

// env: RTCPeerConnection, getUserMedia, fetch, setTimeout, clearTimeout, audio, randomUUID.
// handlers: onActivity(state), onCaption({ speaker, text, final }), onChange(), onState(state), onEnded(reason),
// onError(error), onSaveError(error).
export function createRoomLive({ base, participantId, name, env, handlers = {} }) {
  const room = `${base}/room-live`;
  const recorder = new LineRecorder({ onError: error => handlers.onSaveError?.(error) });
  const holds = new Set();
  let conversation = null;
  let activity = "idle";
  let muted = false;
  let waiting = false;     // told something, and not yet started to answer
  let waitTimer = null;

  const post = (path, body) => send(env, `${room}/${path}`, body);
  const save = line => recorder.add(() => post("lines", line)).then(() => handlers.onChange?.(), () => {});
  // Everything heard so far, saved. A line that is still waiting for the words it answers counts.
  const flush = async () => {
    while (holds.size) await Promise.all([...holds]);
    await recorder.drain();
  };

  // Between being told something and starting to answer the model looks idle, and the page must not take that for
  // a gap in which a teammate can speak. A model that never answers does not hold the meeting up for long.
  const shown = () => (waiting && activity === "idle" ? "thinking" : activity);
  const idleWaiters = new Set();
  const report = () => {
    handlers.onActivity?.(shown());
    if (shown() === "idle") for (const release of [...idleWaiters]) release();
  };
  const settle = () => {
    waiting = false;
    env.clearTimeout(waitTimer);
  };
  const expectReply = () => {
    waiting = true;
    env.clearTimeout(waitTimer);
    waitTimer = env.setTimeout(() => {
      waiting = false;
      report();
    }, REPLY_WAIT_MS);
    handlers.onActivity?.(shown());
  };

  const call = createCall({
    open: callHandlers => startRealtimeSession({
      base, offerUrl: `${room}?participant_id=${encodeURIComponent(participantId)}`,
      toolUrl: tool => `${room}/tools/${encodeURIComponent(tool)}`,
      handlers: callHandlers, ...env,
      conversation: { tools: null, maxToolCalls: TOOL_LIMIT, messages: MESSAGES, transcriptWaitMs: TRANSCRIPT_WAIT_MS, beforeTool: flush },
      onConversation: next => { conversation = next; },
    }),
    handlers: {
      onState: state => handlers.onState?.(state),
      onActivity: state => {
        activity = state;
        if (state !== "idle") settle();
        report();
      },
      onUserText: (turn, text) => {
        if (!text) return;
        handlers.onCaption?.({ speaker: name, text, final: true });
        void save({ participant_id: participantId, event_id: env.randomUUID(), text, source: "microphone" });
      },
      onAnswer: (turn, said, final) => {
        const text = said.trim();
        if (text) handlers.onCaption?.({ speaker: AGENT, text, final });
        if (!final || !text) return;
        const eventId = env.randomUUID();
        const hold = conversation.settled(ANSWER_WAIT_MS).then(() => save({ participant_id: null, event_id: eventId, text, source: "agent" }));
        holds.add(hold);
        void hold.finally(() => holds.delete(hold));
      },
      onTool: () => handlers.onChange?.(),
      onError: error => handlers.onError?.(error),
      onEnded: reason => {
        settle();
        activity = "idle";
        report();
        handlers.onEnded?.(reason);
      },
    },
  });

  const say = (text, options) => {
    if (!call.active) return;
    call.session.say(text, options);
    if (options?.respond !== false) expectReply();
  };

  return {
    get active() { return call.active; },
    get busy() { return call.busy; },
    get activity() { return shown(); },
    get muted() { return muted; },

    // Connect, then open the meeting on the server and tell the model to begin.
    async start({ presentIds = [] } = {}) {
      const session = await call.start();
      if (!session) return;
      try {
        await session.opened;
        const { event } = await post("open", { present_ids: presentIds });
        say(event);
      } catch (error) {
        if (!call.active) return;   // they hung up while it was connecting
        call.stop();
        throw error;
      }
    },
    stop: () => call.stop(),
    setMuted(value) {
      muted = value;
      call.setMuted(value);
    },
    setHeld: value => call.setHeld(value),

    // Resolves once the call is idle, so that a teammate's audio never starts on top of Sabha's. It stops waiting
    // after a while, so a call that never goes quiet cannot hold the meeting up for good.
    whenIdle(ms = IDLE_WAIT_MS) {
      if (!call.active || shown() === "idle") return Promise.resolve();
      return new Promise(resolve => {
        const release = () => {
          idleWaiters.delete(release);
          env.clearTimeout(timer);
          resolve();
        };
        const timer = env.setTimeout(release, ms);
        idleWaiters.add(release);
      });
    },

    // A teammate holds the floor: the server writes and saves their line, once everything before it is saved.
    async teammateLine(teammateId, eventId) {
      await flush();
      await post(`teammates/${encodeURIComponent(teammateId)}/line`, { event_id: eventId });
      return eventId;
    },
    // Sabha hears what a teammate said. A teammate with no voice is read first, so she does not answer before
    // the people in the room could have taken it in; one who was just heard aloud has had that time already.
    async hear(speaker, text, { read = true } = {}) {
      handlers.onCaption?.({ speaker, text, final: true });
      if (read) await pause(env, readingPause(text));
      say(`${speaker}: ${text}`);
    },
    // Nobody answered: the server moves the round on and says what it did, and the model carries on from there.
    async quiet(afterPosition) {
      const { event } = await post("silence", { after_position: afterPosition });
      if (event) {
        handlers.onChange?.();
        say(event);
      }
      return event;
    },
    // Something typed rather than spoken: saved first, so that it is on the record before the model acts on it.
    async typed(text) {
      await recorder.add(() => post("lines", { participant_id: participantId, event_id: env.randomUUID(), text, source: "chat" }));
      handlers.onChange?.();
      handlers.onCaption?.({ speaker: name, text, final: true });
      say(`${name}: ${text}`);
    },
  };
}
