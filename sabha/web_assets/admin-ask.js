import { setupDemoVoice } from "./demo-voice.js";
import { setupRealtimeVoice } from "./admin-realtime.js";
import { offersFreshRun, startFreshRun } from "./fresh-run.mjs";
import { LIVE_REPLY_TYPE, voiceEvents } from "./live-voice.mjs";

function failure(response, detail, fallback) {
  const failed = new Error(typeof detail === "string" ? detail : fallback);
  failed.limit = response.headers.get("X-Sabha-Limit");
  return failed;
}

function element(tag, className, text) {
  const node = document.createElement(tag);
  node.className = className;
  if (text) node.textContent = text;
  return node;
}

export function workspaceQuestions({ demoId, openRecord }) {
  const find = id => document.getElementById(id);
  const ask = find("ask");
  const scroll = find("ask-scroll");
  const welcome = find("ask-welcome");
  const replies = find("ask-replies");
  const input = find("workspace-question");
  const submit = find("workspace-ask-submit");
  const mic = find("workspace-mic");
  const availability = find("workspace-ask-availability");
  const status = find("workspace-voice-status");
  const error = find("workspace-ask-error");
  const callError = find("ask-call-error");
  const stage = find("ask-call");
  const live = find("workspace-live");
  const hangup = find("ask-hangup");
  const panel = find("ask-panel");
  const panelToggle = find("ask-panel-toggle");
  const panelClose = find("ask-panel-close");
  const scrim = find("ask-scrim");
  const newChat = find("ask-new-chat");
  const historyToggle = find("ask-history-toggle");
  const chatList = find("ask-chat-list");
  const historyEmpty = find("ask-history-empty");
  let sending = false;
  let switching = false;
  let available = false;
  let liveAvailable = false;
  let liveInCall = false;
  let activeChat = null;
  let chats = [];

  const viewport = window.visualViewport;
  function sizeForKeyboard() {
    if (viewport?.scale === 1) ask.style.setProperty("--ask-viewport", `${Math.round(viewport.height)}px`);
    else ask.style.removeProperty("--ask-viewport");
  }
  viewport?.addEventListener("resize", sizeForKeyboard);
  sizeForKeyboard();

  async function request(path, options) {
    const response = await fetch(path, options);
    const result = await response.json().catch(() => ({}));
    if (!response.ok) throw failure(response, result.detail, "Couldn’t send this question.");
    return result;
  }

  const base = () => `/api/demos/${encodeURIComponent(demoId())}`;
  const selectionKey = () => `sabhaDemoChat:${demoId()}`;
  function freshRunButton() {
    const fresh = element("button", "ask-fresh-run", "Start a new demo run");
    fresh.type = "button";
    fresh.addEventListener("click", () => startFreshRun({
      storage: { removeItem: key => localStorage.removeItem(key) },
      navigate: path => location.assign(path),
    }));
    return fresh;
  }
  function showError(value) {
    error.replaceChildren(value?.message ?? "");
    callError.replaceChildren(value?.message ?? "");
    if (!offersFreshRun(value?.limit)) return;
    error.append(freshRunButton());
    callError.append(freshRunButton());
  }
  function canAsk() {
    if (!available) availability.focus({ preventScroll: true });
    return available && !switching;
  }
  function showHistory(open) {
    ask.dataset.history = open ? "open" : "closed";
    historyToggle.setAttribute("aria-expanded", String(open));
  }

  function setBusy() {
    const busy = sending || switching;
    submit.disabled = busy;
    newChat.disabled = busy;
    for (const button of chatList.querySelectorAll("button")) button.disabled = busy;
  }

  function renderHistory() {
    historyEmpty.hidden = chats.length > 0;
    chatList.replaceChildren(...chats.map(chat => {
      const item = element("li", "");
      const button = element("button", "", chat.title);
      button.type = "button";
      button.title = chat.title;
      if (activeChat?.id === chat.id) button.setAttribute("aria-current", "true");
      button.addEventListener("click", () => void openChat(chat.id, true));
      item.append(button);
      return item;
    }));
    setBusy();
  }

  function rememberChat() {
    try { sessionStorage.setItem(selectionKey(), activeChat?.id ?? ""); } catch { /* Storage may be restricted. */ }
  }

  async function chatHeaders() {
    if (!activeChat) {
      activeChat = await request(`${base()}/chats`, { method: "POST" });
      rememberChat();
    }
    return { "X-Sabha-Chat": activeChat.id };
  }

  function recordChat(chat) {
    if (!chat) return;
    activeChat = chat;
    chats = [chat, ...chats.filter(item => item.id !== chat.id)];
    renderHistory();
  }

  const nearLatest = () => scroll.scrollHeight - scroll.scrollTop - scroll.clientHeight < 96;
  const scrollToLatest = () => { scroll.scrollTop = scroll.scrollHeight; };
  const voice = setupDemoVoice({
    mic, status, onError: showError, canStart: canAsk,
    onSpeech(speaker) {
      ask.dataset.speaking = speaker;
      stage.dataset.call = speaker === "participant" ? "listening" : speaker === "assistant" ? "speaking"
        : mic.getAttribute("aria-pressed") === "true" ? "idle" : "off";
    },
    async onTurn(body, signal, playClips) {
      if (sending || switching) throw new Error("Wait for the current chat request to finish.");
      sending = true;
      setBusy();
      showError();
      let turn;
      let output;
      let startedClips = false;
      let receivedSentence = false;
      const clips = new ReadableStream({
        start(controller) { output = controller; },
        cancel() { output = null; },
      });
      try {
        const headers = await chatHeaders();
        const response = await fetch(`${base()}/voice`, { method: "POST", headers: { ...headers, Accept: LIVE_REPLY_TYPE }, body, signal });
        if (!response.ok) {
          const { detail } = await response.json().catch(() => ({}));
          throw failure(response, detail, "Couldn’t send this question.");
        }
        if (!response.body || !response.headers.get("Content-Type")?.startsWith(LIVE_REPLY_TYPE)) {
          const reply = await response.json();
          finishTurn(addTurn(reply.transcript), reply);
          recordChat(reply.chat);
          scrollToLatest();
          return { replyAudioUrl: reply.speech_url };
        }
        for await (const event of voiceEvents(response)) {
          signal.throwIfAborted();
          if (event.type === "transcript") {
            turn = addTurn(event.text);
            scrollToLatest();
          } else if (event.type === "sentence") {
            const follow = nearLatest();
            turn.message.textContent = receivedSentence ? `${turn.message.textContent} ${event.text}` : event.text;
            receivedSentence = true;
            if (follow) scrollToLatest();
          } else if (event.type === "audio") {
            if (!startedClips) {
              startedClips = true;
              playClips(clips);
            }
            output?.enqueue(Uint8Array.from(atob(event.mp3), byte => byte.charCodeAt(0)));
          } else if (event.type === "speech_error") {
            showError(new Error(event.detail));
          } else if (event.type === "reply") {
            const follow = nearLatest();
            finishTurn(turn ?? addTurn(event.reply.transcript), event.reply);
            recordChat(event.reply.chat);
            if (follow) scrollToLatest();
            return { replyAudioUrl: receivedSentence ? undefined : event.reply.speech_url };
          } else if (event.type === "error") {
            throw new Error(event.detail);
          }
        }
        throw new Error("The reply was interrupted. Try again.");
      } catch (cause) {
        if (turn) {
          turn.entry.remove();
          welcome.hidden = Boolean(replies.childElementCount);
        }
        throw cause;
      } finally {
        output?.close();
        sending = false;
        setBusy();
      }
    },
    async detectTurn(body, signal) {
      return (await request(`${base()}/voice/end-of-turn`, { method: "POST", body, signal })).complete;
    },
  });

  // The mic and hang-up are the main controls. Live voice is the default; the Sarvam mic is the fallback.
  function syncStage() {
    const usable = available || liveAvailable;
    live.hidden = !liveAvailable;
    mic.hidden = liveAvailable;
    availability.hidden = usable;
    status.hidden = !usable;
  }
  // The Sarvam microphone only runs when live voice isn't available. Stopping it otherwise would
  // overwrite the live caption with its own "Microphone off".
  const stopChain = () => { if (!liveAvailable) voice.stop(); };
  function syncHangup() {
    hangup.disabled = !(liveInCall || mic.getAttribute("aria-pressed") === "true");
  }
  new MutationObserver(syncHangup).observe(mic, { attributes: true, attributeFilter: ["aria-pressed"] });

  const realtime = setupRealtimeVoice({
    elements: { mic: live, status, words: find("ask-call-words"), announce: find("ask-call-announce"), timer: find("ask-call-timer") },
    base, onStart: stopChain,
    chat: { addTurn, finishTurn, scrollToLatest, nearLatest, showError },
    onVisual({ call, speaking }) {
      stage.dataset.call = call;
      ask.dataset.speaking = speaking;
    },
    onCall(inCall) {
      liveInCall = inCall;
      replies.setAttribute("aria-live", inCall ? "off" : "polite");   // don't read the transcript over the live voice
      syncHangup();
    },
    onAvailability(on, seconds) {
      liveAvailable = on;
      live.title = `Talk to Sabha, up to ${Math.round(seconds / 6) / 10} min per call`;
      syncStage();
    },
  });
  hangup.addEventListener("click", () => {
    realtime.stop();
    stopChain();
  });

  function setPanel(open, restoreFocus = true) {
    ask.dataset.panel = open ? "open" : "closed";
    panel.inert = !open;
    scrim.hidden = !open;
    panelToggle.setAttribute("aria-expanded", String(open));
    if (open) {
      panelClose.focus({ preventScroll: true });
      scrollToLatest();
    } else {
      showHistory(false);
      if (restoreFocus) panelToggle.focus({ preventScroll: true });
    }
  }
  panelToggle.addEventListener("click", () => setPanel(ask.dataset.panel !== "open"));
  panelClose.addEventListener("click", () => setPanel(false));
  scrim.addEventListener("click", () => setPanel(false));

  async function openChat(id, focus = false) {
    if (sending || switching) return;
    switching = true;
    setBusy();
    stopChain();
    showError();
    try {
      const chat = id ? await request(`${base()}/chats/${encodeURIComponent(id)}`) : null;
      activeChat = chat;
      replies.replaceChildren();
      welcome.hidden = Boolean(chat?.turns.length);
      for (const turn of chat?.turns ?? []) finishTurn(addTurn(turn.transcript), turn);
      input.value = "";
      rememberChat();
      renderHistory();
      showHistory(false);
      scrollToLatest();
      if (focus) input.focus();
    } catch (cause) {
      showError(cause);
    } finally {
      switching = false;
      setBusy();
    }
  }

  function addTurn(question) {
    const entry = element("li", "ask-turn");
    const bubble = element("p", "ask-question");
    bubble.append(element("span", "sr-only", "You: "), question);
    const response = element("div", "ask-response");
    const message = element("p", "ask-answer", "Checking your question…");
    message.dataset.pending = "true";
    response.append(element("p", "ask-author", "Sabha AI"), message);
    entry.append(bubble, response);
    replies.append(entry);
    welcome.hidden = true;
    return { entry, response, message };
  }

  function finishTurn({ response, message }, reply) {
    message.textContent = reply.answer;
    delete message.dataset.pending;
    document.dispatchEvent(new CustomEvent("sabha-tour", { detail: "ask-answered" }));
    const actions = element("div", "ask-reply-actions");
    if (reply.speech_url) {
      const play = element("button", "ask-replay");
      play.type = "button";
      play.setAttribute("aria-label", "Play reply");
      play.title = "Play reply";
      play.innerHTML = '<svg class="ui-icon" aria-hidden="true"><use href="/assets/icons.svg#audio"></use></svg>';
      play.addEventListener("click", () => void voice.play(reply.speech_url));
      actions.append(play);
    }
    const citations = element("div", "ask-citations");
    for (const source of reply.sources ?? []) {
      const label = source.key ? `${source.key} · ${source.title}` : `${source.title} · ${source.speaker}`;
      if (source.url) {
        const link = element("a", "ask-citation", label);
        link.href = source.url;
        link.target = "_blank";
        link.rel = "noopener";
        citations.append(link);
      } else if (source.room_id && source.event_id) {
        const button = element("button", "ask-citation", label);
        button.type = "button";
        button.addEventListener("click", () => void openRecord(source.room_id, source.event_id).catch(showError));
        citations.append(button);
      }
    }
    if (citations.childElementCount) {
      const sources = element("details", "ask-sources");
      sources.append(element("summary", "", reply.sourcesLabel ?? "Sources"), citations);
      actions.append(sources);
    }
    if (actions.childElementCount) response.append(actions);
  }

  newChat.addEventListener("click", () => void openChat(null, true));
  historyToggle.addEventListener("click", () => {
    const open = historyToggle.getAttribute("aria-expanded") !== "true";
    showHistory(open);
    if (open) newChat.focus();
  });
  ask.addEventListener("keydown", event => {
    if (event.key !== "Escape") return;
    if (historyToggle.getAttribute("aria-expanded") === "true") {
      showHistory(false);
      historyToggle.focus();
    } else if (ask.dataset.panel === "open") {
      setPanel(false);
    }
  });

  find("workspace-ask-form").addEventListener("submit", async event => {
    event.preventDefault();
    const text = input.value.trim();
    if (sending || switching) return;
    if (!text) {
      showError(new Error("Type a question to send it."));
      input.focus();
      return;
    }
    if (!canAsk()) return;
    showError();
    input.value = "";
    sending = true;
    setBusy();
    const turn = addTurn(text);
    scrollToLatest();
    try {
      const headers = await chatHeaders();
      const reply = await request(`${base()}/ask`, { method: "POST", headers: { ...headers, "Content-Type": "application/json" },
        body: JSON.stringify({ text }) });
      const follow = nearLatest();
      finishTurn(turn, reply);
      recordChat(reply.chat);
      if (follow) scrollToLatest();
    } catch (cause) {
      turn.entry.remove();
      welcome.hidden = Boolean(replies.childElementCount);
      if (!input.value) input.value = text;
      showError(cause);
    } finally {
      sending = false;
      setBusy();
    }
  });

  return {
    stop() {
      stopChain();
      realtime.stop();   // leaving Ask hangs up, so nothing keeps listening out of sight
      setPanel(false, false);
    },
    async loadHistory() {
      try {
        chats = await request(`${base()}/chats`);
        renderHistory();
        let saved = null;
        try { saved = sessionStorage.getItem(selectionKey()); } catch { /* Storage may be restricted. */ }
        const chat = saved === null ? chats[0] : chats.find(item => item.id === saved);
        if (chat && !activeChat) await openChat(chat.id);
      } catch (cause) {
        showError(cause);
      }
    },
    async checkAvailability() {
      let detail;
      try {
        const result = await request("/api/demo/voice");
        available = result.available === true;
        detail = result.detail || "Chat and voice need a configured provider on this server.";
      } catch {
        available = false;
        detail = "Couldn’t reach Sabha AI. Reload this page to try again.";
      }
      availability.textContent = detail;
      syncStage();
      mic.setAttribute("aria-describedby", available ? status.id : availability.id);
    },
  };
}
