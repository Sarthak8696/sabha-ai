import { setupDemoVoice } from "./demo-voice.js";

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
  const examples = [...ask.querySelectorAll("[data-question]")];
  const status = find("workspace-voice-status");
  const error = find("workspace-ask-error");
  let sending = false;
  let available = false;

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
    if (!response.ok) throw new Error(typeof result.detail === "string" ? result.detail : "Couldn’t send this question.");
    return result;
  }

  const base = () => `/api/demos/${encodeURIComponent(demoId())}`;
  const showError = value => { error.textContent = value?.message ?? ""; };
  function canAsk() {
    if (!available) availability.focus({ preventScroll: true });
    return available;
  }
  const nearLatest = () => scroll.scrollHeight - scroll.scrollTop - scroll.clientHeight < 96;
  const scrollToLatest = () => { scroll.scrollTop = scroll.scrollHeight; };
  const voice = setupDemoVoice({
    mic, status, onError: showError, canStart: canAsk,
    onSpeech(speaker) { ask.dataset.speaking = speaker; },
    async onTurn(body, signal) {
      showError();
      const reply = await request(`${base()}/voice`, { method: "POST", body, signal });
      signal.throwIfAborted();
      const follow = nearLatest();
      const turn = addTurn(reply.transcript);
      finishTurn(turn, reply);
      if (follow) scrollToLatest();
      return { replyAudioUrl: reply.speech_url };
    },
    async detectTurn(body, signal) {
      return (await request(`${base()}/voice/end-of-turn`, { method: "POST", body, signal })).complete;
    },
  });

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
      sources.append(element("summary", "", "Sources"), citations);
      actions.append(sources);
    }
    if (actions.childElementCount) response.append(actions);
  }

  for (const example of examples) {
    example.addEventListener("click", () => {
      input.value = example.dataset.question;
      input.focus();
    });
  }
  find("workspace-ask-form").addEventListener("submit", async event => {
    event.preventDefault();
    const text = input.value.trim();
    if (sending) return;
    if (!text) {
      showError(new Error("Type a question to send it."));
      input.focus();
      return;
    }
    if (!canAsk()) return;
    showError();
    input.value = "";
    sending = true;
    submit.disabled = true;
    const turn = addTurn(text);
    scrollToLatest();
    try {
      const reply = await request(`${base()}/ask`, { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ text }) });
      const follow = nearLatest();
      finishTurn(turn, reply);
      if (follow) scrollToLatest();
    } catch (cause) {
      turn.entry.remove();
      welcome.hidden = Boolean(replies.childElementCount);
      if (!input.value) input.value = text;
      showError(cause);
    } finally {
      sending = false;
      submit.disabled = false;
    }
  });

  return {
    stop: voice.stop,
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
      availability.hidden = available;
      availability.textContent = available ? "" : detail;
      status.hidden = !available;
      mic.setAttribute("aria-describedby", available ? status.id : availability.id);
    },
  };
}
