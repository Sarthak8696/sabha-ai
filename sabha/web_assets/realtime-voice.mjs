// Realtime voice: the browser talks to the speech model directly over WebRTC. Our server does the
// handshake and runs the tools the model asks for: read-only workspace lookups for Ask, the meeting
// room's own tools for the room. This file holds the logic that can be tested without a browser:
// turning data-channel events into chat turns, answering tool calls, and setting up and ending a session.

export const MAX_TOOL_CALLS = 12;
const DEFAULT_SECONDS = 120;
const TOOLS = new Set(["search_workspace", "read_workspace_records"]);
const ASK_MESSAGES = {
  failed: "I couldn’t read the workspace records just now. Say you can’t confirm it.",
  limit: "I’ve looked up enough for one conversation. Answer from what you already have, or say you can’t confirm it.",
};
const FAILED = ["failed", "closed"];

function parse(text) {
  try {
    const value = JSON.parse(text);
    return value && typeof value === "object" && !Array.isArray(value) ? value : null;
  } catch {
    return null;
  }
}

export function toolCalls(event) {
  if (event?.type !== "response.done") return [];
  // A cancelled, incomplete or failed response may carry half-made calls. Only a finished one is acted on.
  if (event.response?.status && event.response.status !== "completed") return [];
  return (event.response?.output ?? [])
    .filter(item => item?.type === "function_call")
    .map(item => ({ callId: item.call_id, name: item.name, arguments: parse(item.arguments) }));
}

export class RealtimeConversation {
  // tools: the names this page lets the model call, or null to leave that to the server. beforeTool and
  // transcriptWaitMs let a page finish what it owes the server first: a tool call is about whoever spoke last,
  // so the words just spoken have to have arrived and been saved before it runs.
  constructor({
    send, callTool, handlers, tools = TOOLS, maxToolCalls = MAX_TOOL_CALLS, messages = ASK_MESSAGES,
    beforeTool, transcriptWaitMs = 0, setTimeout: later = globalThis.setTimeout, clearTimeout: cancel = globalThis.clearTimeout,
  }) {
    this.send = send;
    this.callTool = callTool;
    this.handlers = handlers;
    this.tools = tools;
    this.maxToolCalls = maxToolCalls;
    this.messages = messages;
    this.beforeTool = beforeTool;
    this.transcriptWaitMs = transcriptWaitMs;
    this.later = later;
    this.cancel = cancel;
    this.untranscribed = new Set();
    this.waiters = [];
    this.inFlight = 0;
    this.replyQueued = false;
    this.current = null;
    this.items = new Map();
    this.responses = new Map();
    this.nextId = 1;
    this.toolCount = 0;
    this.state = "idle";
    this.playback = false;       // the provider reports when its audio starts and stops
    this.audioPlaying = false;   // its audio is playing now, which can outlast the reply that made it
  }

  // What the call is doing right now, for the page to show: idle, listening, thinking or speaking.
  setState(state) {
    if (state === this.state) return;
    this.state = state;
    this.notify("onActivity", state);
  }

  notify(name, ...args) {
    this.handlers[name]?.(...args);
  }

  open() {
    const turn = { id: this.nextId++, segments: new Map(), sources: new Map(), responded: false, closed: false };
    this.current = turn;
    this.notify("onTurn", turn.id);
    return turn;
  }

  active() {
    return this.current && !this.current.closed ? this.current : this.open();
  }

  // Resolves once everything the user has said so far has been transcribed, or after `ms`, whichever is first.
  settled(ms) {
    if (!this.untranscribed.size) return Promise.resolve();
    return new Promise(resolve => {
      const finish = () => {
        this.cancel(timer);
        this.waiters = this.waiters.filter(waiter => waiter !== finish);
        resolve();
      };
      // A transcript that has not come by now is given up on, so one lost transcript cannot hold up every call after it.
      const timer = this.later(() => { this.untranscribed.clear(); finish(); }, ms);
      this.waiters.push(finish);
    });
  }

  transcribed(itemId) {
    this.untranscribed.delete(itemId);
    if (!this.untranscribed.size) for (const waiter of [...this.waiters]) waiter();
  }

  // Say something to the model as text (what a teammate said, or something that happened in the meeting) and
  // ask it to reply. A reply that is already under way is left alone and the new one follows it.
  say(text, { respond = true } = {}) {
    this.send({ type: "conversation.item.create", item: { type: "message", role: "user", content: [{ type: "input_text", text }] } });
    if (!respond) return;
    if (this.inFlight > 0) this.replyQueued = true;
    else this.send({ type: "response.create" });
  }

  text(turn) {
    return [...turn.segments.values()].filter(Boolean).join(" ");
  }

  finish(turn, interrupted = false) {
    turn.closed = true;
    if (interrupted) this.notify("onAnswer", turn.id, this.text(turn), true, true);
    else this.notify("onAnswer", turn.id, this.text(turn), true);
    if (turn.sources.size) this.notify("onSources", turn.id, [...turn.sources.values()]);
  }

  async handle(event) {
    switch (event?.type) {
      case "input_audio_buffer.speech_started":
        if (this.current && !this.current.closed && this.current.responded) this.finish(this.current, true);
        this.active();
        this.setState("listening");
        break;
      case "input_audio_buffer.speech_stopped":
        this.setState("thinking");
        break;
      case "output_audio_buffer.started":
        this.playback = true;
        this.audioPlaying = true;
        this.setState("speaking");
        break;
      case "output_audio_buffer.stopped":
      case "output_audio_buffer.cleared":
        this.playback = true;
        this.audioPlaying = false;
        if (this.state === "speaking") this.setState("idle");   // after an interruption it is already listening
        break;
      case "input_audio_buffer.committed":
        this.items.set(event.item_id, this.active());
        this.untranscribed.add(event.item_id);
        break;
      case "conversation.item.input_audio_transcription.completed": {
        const turn = this.items.get(event.item_id) ?? this.active();
        this.notify("onUserText", turn.id, String(event.transcript ?? "").trim());
        this.transcribed(event.item_id);
        break;
      }
      case "conversation.item.input_audio_transcription.failed":
        this.transcribed(event.item_id);
        break;
      case "response.created": {
        this.inFlight += 1;
        const turn = this.active();
        turn.responded = true;
        this.responses.set(event.response?.id, turn);
        if (this.state !== "speaking") this.setState("thinking");
        break;
      }
      case "response.output_audio_transcript.delta":
      case "response.output_audio_transcript.done": {
        const turn = this.responses.get(event.response_id);
        if (!turn || turn.closed) break;
        const done = event.type.endsWith(".done");
        if (!done) this.setState("speaking");
        turn.segments.set(event.response_id, done ? String(event.transcript ?? "") : (turn.segments.get(event.response_id) ?? "") + String(event.delta ?? ""));
        this.notify("onAnswer", turn.id, this.text(turn), false);
        break;
      }
      case "response.done": {
        this.inFlight = Math.max(0, this.inFlight - 1);
        const turn = this.responses.get(event.response?.id) ?? this.current;
        const calls = toolCalls(event);
        if (calls.length) {
          // The words are all generated, but they may still be playing: she is not only thinking while she is audible.
          this.setState(this.audioPlaying ? "speaking" : "thinking");
          await this.answer(calls, turn);
        } else {
          if (turn && !turn.closed) this.finish(turn);
          if (!this.playback || (this.state === "thinking" && !this.audioPlaying)) this.setState("idle");
          if (this.replyQueued && this.inFlight === 0) {
            this.replyQueued = false;
            this.send({ type: "response.create" });
          }
        }
        break;
      }
      case "error":
        this.notify("onError", new Error("Live voice hit a problem. End it and start it again."));
        break;
    }
  }

  async answer(calls, turn) {
    if (this.transcriptWaitMs) await this.settled(this.transcriptWaitMs);
    if (this.beforeTool) await this.beforeTool();   // no await when there is nothing to wait for: a lookup starts at once
    for (const call of calls) {
      const output = await this.run(call, turn);
      this.send({ type: "conversation.item.create", item: { type: "function_call_output", call_id: call.callId, output: JSON.stringify(output) } });
    }
    // After an interruption a newer answer is already underway. File the result, but don't start another response,
    // unless the page has said something that is still waiting for a reply.
    if (!turn?.closed || this.replyQueued) {
      this.replyQueued = false;
      this.send({ type: "response.create" });
    }
  }

  async run({ name, arguments: args }, turn) {
    if (this.tools && !this.tools.has(name)) return { error: "That isn’t something I can look up." };
    if (args === null) return { error: "I couldn’t read that request." };
    if (this.toolCount >= this.maxToolCalls) return { error: this.messages.limit };
    this.toolCount += 1;
    try {
      const { result, sources = [] } = await this.callTool(name, args);
      for (const source of sources) turn?.sources.set(source.id, source);
      this.notify("onTool", name, result);
      return result;
    } catch {
      return { error: this.messages.failed };
    }
  }
}

function failure(response, body) {
  const message = typeof body?.detail === "string" ? body.detail : "Live voice couldn’t start. Try again, or use the microphone button.";
  return Object.assign(new Error(message), { limit: response.headers.get("X-Sabha-Limit") });
}

// offerUrl and toolUrl let another page point the session at its own endpoints; conversation sets up
// how its tool calls are run; onConversation hands the page the conversation as soon as it exists.
export async function startRealtimeSession({
  base, handlers, RTCPeerConnection, getUserMedia, fetch, setTimeout, clearTimeout, audio,
  offerUrl = `${base}/realtime`, toolUrl = name => `${base}/realtime/tools/${encodeURIComponent(name)}`,
  conversation: conversationOptions = {}, onConversation,
}) {
  let stream;
  try {
    stream = await getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } });
  } catch (cause) {
    throw new Error(cause?.name === "NotAllowedError" || cause?.name === "SecurityError"
      ? "Microphone access was blocked. Allow it in your browser to talk live."
      : "Couldn’t open the microphone.");
  }
  const peer = new RTCPeerConnection();
  let channel = null;
  let timer = null;
  let ended = false;
  let seconds = DEFAULT_SECONDS;
  let muted = false;
  let held = false;
  let conversation = null;
  let openChannel;
  let abandonChannel;
  const opened = new Promise((resolve, reject) => { openChannel = resolve; abandonChannel = reject; });
  opened.catch(() => {});   // the page may not be waiting, and that alone is not an error

  function release() {
    ended = true;
    abandonChannel(new Error("The call ended before it connected."));
    clearTimeout(timer);
    try { channel?.close(); } catch { /* Already closed. */ }
    try { peer.close(); } catch { /* Already closed. */ }
    for (const track of stream.getTracks()) track.stop();
  }
  function end(reason) {
    if (ended) return;
    release();
    handlers.onEnded?.(reason);
  }

  // Once the session has ended, nothing it was doing may reach the page or the channel.
  const live = Object.fromEntries(Object.entries(handlers).map(([name, handler]) => [
    name, name === "onEnded" ? handler : (...args) => { if (!ended) handler(...args); },
  ]));

  try {
    live.onState?.("connecting");
    for (const track of stream.getTracks()) peer.addTrack(track, stream);
    peer.addEventListener("track", event => {
      audio.srcObject = event.streams[0];
      audio.autoplay = true;
    });
    peer.addEventListener("connectionstatechange", () => {
      if (FAILED.includes(peer.connectionState)) end("lost");
    });
    channel = peer.createDataChannel("oai-events");
    conversation = new RealtimeConversation({
      send: event => { if (!ended) channel.send(JSON.stringify(event)); },
      handlers: live, setTimeout, clearTimeout,
      async callTool(name, args) {
        const response = await fetch(toolUrl(name), {
          method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ arguments: args }),
        });
        if (!response.ok) throw new Error("The lookup failed.");
        return response.json();
      },
      ...conversationOptions,
    });
    onConversation?.(conversation);
    channel.addEventListener("open", () => {
      live.onState?.("live");
      openChannel();
    });
    channel.addEventListener("message", message => {
      const event = ended ? null : parse(message.data);
      if (!event) return undefined;
      return conversation.handle(event).catch(() => live.onError?.(new Error("Live voice hit a problem. End it and start it again.")));
    });
    const offer = await peer.createOffer();
    await peer.setLocalDescription(offer);
    const response = await fetch(offerUrl, { method: "POST", headers: { "Content-Type": "application/sdp" }, body: offer.sdp });
    if (!response.ok) throw failure(response, await response.json().catch(() => null));
    seconds = Number(response.headers.get("X-Sabha-Realtime-Seconds")) || DEFAULT_SECONDS;
    await peer.setRemoteDescription({ type: "answer", sdp: await response.text() });
    timer = setTimeout(() => end("time"), seconds * 1000);
  } catch (cause) {
    release();
    throw cause;
  }
  // Muted is the person's choice. Held is the page's, while something else is being said aloud; it never unmutes anyone.
  const apply = () => { for (const track of stream.getTracks()) track.enabled = !(muted || held); };
  return {
    seconds,
    opened,
    conversation,
    setMuted(value) { muted = value; apply(); },
    setHeld(value) { held = value; apply(); },
    say: (text, options) => { if (!ended) conversation.say(text, options); },
    stop: () => end("stopped"),
  };
}

// One call at a time, for the page. Each start gets its own attempt, so a start that was cancelled
// while the browser waited for the microphone can never end up as the live call, or disturb the next one.
export function createCall({ open, handlers }) {
  let attempt = 0;
  let starting = false;
  let session = null;

  const forAttempt = id => Object.fromEntries(Object.entries(handlers).map(([name, handler]) => [
    name, (...args) => {
      if (attempt !== id) return;
      if (name === "onEnded") {
        session = null;
        starting = false;
      }
      handler?.(...args);
    },
  ]));

  return {
    get active() { return session !== null; },
    get busy() { return starting || session !== null; },
    async start() {
      if (session || starting) return undefined;
      const id = ++attempt;
      starting = true;
      let opened;
      try {
        opened = await open(forAttempt(id));
      } catch (cause) {
        if (attempt !== id) return undefined;
        starting = false;
        throw cause;
      }
      if (attempt !== id) {
        opened.stop();
        return undefined;
      }
      starting = false;
      session = opened;
      return opened;
    },
    stop() {
      if (session) {
        session.stop();
      } else if (starting) {
        attempt += 1;
        starting = false;
        handlers.onEnded?.("stopped");
      }
    },
    setMuted(muted) {
      session?.setMuted(muted);
    },
    setHeld(held) {
      session?.setHeld(held);
    },
    get session() { return session; },
  };
}
