import { setupDemoVoice } from "./demo-voice.js";

export function workspaceQuestions({ demoId, openRecord }) {
  const find = id => document.getElementById(id);
  const input = find("workspace-question");
  const submit = find("workspace-ask-submit");
  const mic = find("workspace-mic");
  const status = find("workspace-voice-status");
  const error = find("workspace-ask-error");

  async function request(path, options) {
    const response = await fetch(path, options);
    const result = await response.json();
    if (!response.ok) throw new Error(typeof result.detail === "string" ? result.detail : "Couldn’t send this question.");
    return result;
  }
  const base = () => `/api/demos/${encodeURIComponent(demoId())}`;
  const showError = value => { error.textContent = value?.message ?? ""; };
  const voice = setupDemoVoice({
    mic, status, onError: showError,
    async onTurn(body, signal) {
      showError();
      const reply = await request(`${base()}/voice`, { method: "POST", body, signal });
      signal.throwIfAborted();
      render(reply);
      return { replyAudioUrl: reply.speech_url };
    },
    async detectTurn(body, signal) {
      return (await request(`${base()}/voice/end-of-turn`, { method: "POST", body, signal })).complete;
    },
  });

  function render(reply) {
    const entry = document.createElement("li");
    for (const [label, value] of [["You", reply.transcript], ["Sabha AI", reply.answer]]) {
      const line = document.createElement("p");
      const author = document.createElement("strong");
      author.textContent = label;
      line.append(author, ` · ${value}`);
      entry.append(line);
    }
    const actions = document.createElement("div");
    actions.className = "form-actions";
    for (const source of reply.sources) {
      const label = source.key ? `${source.key} · ${source.title}` : `${source.title} · ${source.speaker}`;
      if (source.url) {
        const link = document.createElement("a");
        link.href = source.url;
        link.textContent = label;
        actions.append(link);
      } else if (source.room_id && source.event_id) {
        const button = document.createElement("button");
        button.type = "button";
        button.textContent = label;
        button.addEventListener("click", () => void openRecord(source.room_id, source.event_id).catch(showError));
        actions.append(button);
      }
    }
    if (reply.speech_url) {
      const play = document.createElement("button");
      play.type = "button";
      play.textContent = "Play reply";
      play.addEventListener("click", () => void voice.play(reply.speech_url));
      actions.append(play);
    }
    entry.append(actions);
    find("ask-replies").append(entry);
  }

  for (const example of document.querySelectorAll(".ask-examples button")) {
    example.addEventListener("click", () => { input.value = example.textContent; input.focus(); });
  }
  find("workspace-ask-form").addEventListener("submit", async event => {
    event.preventDefault();
    const text = input.value.trim();
    if (!text || submit.disabled) return;
    showError();
    submit.disabled = true;
    submit.textContent = "Asking…";
    try {
      render(await request(`${base()}/ask`, { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ text }) }));
      if (input.value.trim() === text) input.value = "";
    } catch (cause) {
      showError(cause);
    } finally {
      submit.disabled = false;
      submit.textContent = "Ask Sabha AI";
    }
  });

  return {
    stop: voice.stop,
    async checkAvailability() {
      try {
        if ((await request("/api/demo/voice")).available) return;
        submit.disabled = true;
        mic.hidden = true;
        status.textContent = "Question answering needs a configured model on this server.";
      } catch (cause) { showError(cause); }
    },
  };
}
