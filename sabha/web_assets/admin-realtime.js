import { createCall, startRealtimeSession } from "./realtime-voice.mjs";

function element(tag, className, text) {
  const node = document.createElement(tag);
  node.className = className;
  if (text) node.textContent = text;
  return node;
}

const START = "Tap the mic to talk to Sabha";
const CAPTION = {
  connecting: "Connecting…",
  idle: "I’m listening. Go ahead.",
  listening: "Hearing you",
  thinking: "Thinking…",
  speaking: "Sabha is speaking",
  muted: "Muted. Tap the mic to unmute.",
};
const ENDED = {
  time: "That call reached its time limit. Tap the mic to start another.",
  lost: "The call lost its connection. Tap the mic to try again.",
};

// The live call on the Ask screen: a mic that starts, mutes and unmutes, and a hang-up that ends it.
// `chat` is what admin-ask.js lends us to draw turns into the transcript panel.
export function setupRealtimeVoice({ elements, base, chat, onStart, onVisual, onCall, onAvailability }) {
  const { mic, status, words, announce, timer } = elements;
  const audio = element("audio", "sr-only");
  audio.setAttribute("aria-hidden", "true");
  mic.after(audio);
  const turns = new Map();
  let state = "off";
  let muted = false;
  let ticking = null;
  let endsAt = 0;

  function render(note) {
    const inCall = state !== "off";
    const call = !inCall ? "off" : state === "idle" && muted ? "muted" : state;
    status.textContent = note ?? (call === "off" ? START : CAPTION[call]);
    mic.dataset.muted = String(muted);
    mic.setAttribute("aria-label", !inCall ? "Start talking" : muted ? "Unmute" : "Mute");
    onVisual({ call, speaking: call === "listening" ? "participant" : call === "speaking" ? "assistant" : "idle" });
    onCall(inCall);
  }

  function tick() {
    const left = Math.max(0, Math.round((endsAt - Date.now()) / 1000));
    timer.textContent = `${Math.floor(left / 60)}:${String(left % 60).padStart(2, "0")} left`;
  }
  function beginTimer(seconds) {
    endsAt = Date.now() + seconds * 1000;
    tick();
    timer.hidden = false;
    ticking = window.setInterval(tick, 1000);
  }
  function stopTimer() {
    window.clearInterval(ticking);
    timer.hidden = true;
  }

  function reset() {
    state = "off";
    muted = false;
    turns.clear();
    stopTimer();
    words.textContent = "";
  }

  const call = createCall({
    open: handlers => {
      if (!window.RTCPeerConnection || !navigator.mediaDevices?.getUserMedia) {
        throw new Error("This browser can’t do live voice. Try a recent Chrome, Edge, Safari or Firefox.");
      }
      return startRealtimeSession({
        base: base(), handlers, audio,
        RTCPeerConnection: window.RTCPeerConnection,
        getUserMedia: constraints => navigator.mediaDevices.getUserMedia(constraints),
        fetch: (...args) => fetch(...args),
        setTimeout: (...args) => window.setTimeout(...args),
        clearTimeout: handle => window.clearTimeout(handle),
      });
    },
    handlers: {
      onState(next) {
        if (next === "live") {
          state = "idle";
          render();
        }
      },
      onActivity(next) {
        state = next;
        render();
      },
      onTurn(id) {
        const turn = chat.addTurn("Listening…");
        turns.set(id, turn);
        chat.scrollToLatest();
      },
      onUserText(id, text) {
        const bubble = turns.get(id)?.entry.querySelector(".ask-question");
        if (bubble && text) bubble.replaceChildren(element("span", "sr-only", "You: "), text);
        if (text) words.textContent = `“${text}”`;
      },
      onAnswer(id, text, final, interrupted) {
        const turn = turns.get(id);
        if (!turn) return;
        const shown = text || (interrupted ? "Interrupted before I answered." : final ? "No answer came back. Try asking again." : "…");
        const follow = chat.nearLatest();
        turn.message.textContent = shown;
        words.textContent = shown;
        if (final) {
          delete turn.message.dataset.pending;
          announce.textContent = shown;
          document.dispatchEvent(new CustomEvent("sabha-tour", { detail: "ask-answered" }));
        }
        if (follow) chat.scrollToLatest();
      },
      onSources(id, sources) {
        const turn = turns.get(id);
        if (turn) chat.finishTurn(turn, { answer: turn.message.textContent, sources, sourcesLabel: "Retrieved sources" });
      },
      onError: chat.showError,
      onEnded(reason) {
        reset();
        render(ENDED[reason]);
      },
    },
  });

  async function start() {
    chat.showError();
    announce.textContent = "";
    onStart();
    muted = false;
    state = "connecting";
    render();
    try {
      const opened = await call.start();
      if (opened) beginTimer(opened.seconds);
    } catch (cause) {
      reset();
      render();
      chat.showError(cause);
    }
  }

  mic.addEventListener("click", () => {
    if (!call.busy) void start();
    else if (call.active) {
      muted = !muted;
      call.setMuted(muted);
      render();
    }
  });
  window.addEventListener("pagehide", () => call.stop());

  fetch("/api/demo/realtime").then(response => response.json()).then(result => {
    if (!result.available) return;
    if (state === "off") render();   // replaces the Sarvam microphone's "Microphone off" caption
    onAvailability(true, result.seconds);
  }).catch(() => { /* Live voice stays off; the Sarvam microphone remains. */ });

  return { stop: () => call.stop() };
}
