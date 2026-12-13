import { setupDemoVoice } from "./demo-voice.js";

const element = id => document.getElementById(id);
const start = element("start-demo");
const params = new URLSearchParams(location.search);
const views = ["meeting", "board", "followups"];
let runId = params.get("run");
let view = views.includes(params.get("view")) ? params.get("view") : "meeting";
let lastState;
let fetching = false;
let approvalIds = new Set();
const voicePanel = element("demo-voice");
const voiceQuestion = element("demo-question");
const voiceAsk = element("demo-ask");

const voice = setupDemoVoice({
  mic: element("demo-mic"),
  label: element("demo-mic-label"),
  status: element("demo-voice-status"),
  onError: showVoiceError,
  async onTurn(audio, signal) {
    showVoiceError();
    const reply = await api(`/api/demos/${runId}/voice`, "POST", { body: audio, signal });
    signal.throwIfAborted();
    renderVoiceTurn(reply);
    return { replyAudioUrl: reply.speech_url };
  },
  async detectTurn(audio, signal) {
    return (await api(`/api/demos/${runId}/voice/end-of-turn`, "POST", { body: audio, signal })).complete;
  },
});

function elementWith(tag, text, className) {
  const node = document.createElement(tag);
  node.textContent = text;
  if (className) node.className = className;
  return node;
}

function viewURL(next, source) {
  const query = new URLSearchParams({ run: runId, view: next });
  return `/?${query}${source ? `#source-${encodeURIComponent(source)}` : ""}`;
}

async function api(path, method = "GET", options) {
  const response = await fetch(path, { method, ...options });
  if (!response.ok) {
    const data = await response.json().catch(() => ({}));
    throw new Error(typeof data.detail === "string" ? data.detail : "The demo could not complete that step. Try again.");
  }
  if (response.status !== 204) return response.json();
}

function showError(error) {
  const errorMessage = element("error");
  errorMessage.textContent = error?.message ?? "";
  errorMessage.hidden = !error;
}

function showVoiceError(error) {
  const errorMessage = element("demo-voice-error");
  errorMessage.textContent = error?.message ?? "";
  errorMessage.hidden = !error;
}

function renderVoiceTurn(reply) {
  const row = document.createElement("li");
  const sources = document.createElement("details");
  const question = document.createElement("p");
  const answer = document.createElement("p");
  question.append(elementWith("strong", "You · "), reply.transcript);
  answer.append(elementWith("strong", "Sabha AI · "), reply.answer);
  row.append(question, answer);
  if (reply.sources?.length) {
    sources.append(elementWith("summary", "Sources"));
    for (const source of reply.sources) {
      const link = elementWith("a", source.title);
      link.href = source.url ?? viewURL(approvalIds.has(source.id) ? "board" : "meeting", source.event_id);
      sources.append(link);
    }
    row.append(sources);
  }
  if (reply.speech_url) {
    const replay = elementWith("button", "Play reply", "voice-replay");
    replay.type = "button";
    replay.addEventListener("click", () => {
      showVoiceError();
      void voice.play(reply.speech_url);
    });
    row.append(replay);
  }
  const turns = element("demo-voice-turns");
  turns.append(row);
  if (turns.children.length > 6) turns.firstElementChild.remove();
}

element("demo-ask-form").addEventListener("submit", async event => {
  event.preventDefault();
  const text = voiceQuestion.value.trim();
  if (!text || voiceAsk.disabled) return;
  showVoiceError();
  voiceAsk.disabled = true;
  voiceAsk.textContent = "Asking…";
  try {
    const reply = await api(`/api/demos/${runId}/ask`, "POST", {
      headers: { "Content-Type": "application/json" }, body: JSON.stringify({ text }),
    });
    renderVoiceTurn(reply);
    if (voiceQuestion.value.trim() === text) voiceQuestion.value = "";
  } catch (error) {
    showVoiceError(error);
  } finally {
    voiceAsk.disabled = false;
    voiceAsk.textContent = "Ask";
  }
});

async function revealVoice() {
  const slot = element(view).querySelector(".voice-slot");
  if (!slot) return;
  try {
    if (!(await api("/api/demo/voice")).available) return;
  } catch {
    return;
  }
  element("demo-voice-prompt").textContent = view === "followups" ? "Try “What changed after the meeting?”"
    : "Try “What’s holding up Checkout?”";
  slot.append(voicePanel);
  voicePanel.hidden = false;
}

function renderTaskStatus({ tasks, approvals, edges }) {
  const byId = new Map(approvals.map(approval => [approval.id, approval]));
  element("task-status").replaceChildren(...tasks.map(task => {
    const upstream = edges.filter(edge => edge.task_id === task.id).map(edge => byId.get(edge.approval_id));
    const pending = upstream.filter(item => item && !item.resolved_at);
    const ready = upstream.length > 0 && upstream.every(item => item?.resolved_at);
    const row = document.createElement("li");
    const waiting = pending.map(item => item.title.toLowerCase()).join(", ");
    const status = ready ? `Dependencies clear · awaiting ${task.speaker}’s confirmation`
      : `Waiting on ${waiting || "a linked dependency"}`;
    row.append(elementWith("h3", task.title), elementWith("p", status, ready ? "status ready" : "status"));
    return row;
  }));
}

function renderMeeting({ tasks }) {
  element("meeting-sources").replaceChildren(...tasks.map(task => {
    const row = document.createElement("li");
    row.id = `source-${task.event_id}`;
    row.tabIndex = -1;
    const label = elementWith("div", "", "record-label");
    label.append(elementWith("h3", task.title), elementWith("span", task.speaker, "eyebrow"));
    row.append(label, elementWith("blockquote", `“${task.quote}”`));
    return row;
  }));
}

async function approve(item, button) {
  showError();
  button.disabled = true;
  button.textContent = "Saving…";
  try {
    await api(`/api/demos/${runId}/approvals/${item.id}`, "PUT");
    await refresh();
    element("open-followups").focus();
  } catch (error) {
    showError(error);
  } finally {
    button.disabled = false;
    button.textContent = "Mark resolved";
  }
}

function renderBoard({ approvals }) {
  element("release-board").replaceChildren(...approvals.map(item => {
    const row = elementWith("li", "", "approval");
    row.id = `source-${item.event_id}`;
    row.tabIndex = -1;
    const copy = document.createElement("div");
    copy.append(elementWith("h3", item.title), elementWith("p", item.resolved_at ? "Resolved" : "Open",
      item.resolved_at ? "status ready" : "status"));
    row.append(copy);
    if (!item.resolved_at) {
      const button = elementWith("button", "Mark resolved", "control");
      button.type = "button";
      button.setAttribute("aria-label", `Mark ${item.title} resolved`);
      button.addEventListener("click", () => void approve(item, button));
      row.append(button);
    }
    return row;
  }));
}

function dateTime(iso) {
  const date = new Date(iso);
  const time = elementWith("time", date.toLocaleTimeString([], { hour: "numeric", minute: "2-digit", second: "2-digit" }));
  time.dateTime = iso;
  return time;
}

function renderFollowups({ followups }) {
  element("followup-status").textContent = followups.length
    ? `${followups.length} ${followups.length === 1 ? "follow-up" : "follow-ups"} delivered`
    : "Waiting for a dependency to clear.";
  element("followup-list").replaceChildren(...followups.map(update => {
    const row = elementWith("li", "", "receipt");
    const label = elementWith("div", "", "record-label");
    label.append(elementWith("strong", "Sabha AI"), dateTime(update.created_at));
    const evidence = document.createElement("details");
    evidence.append(elementWith("summary", "See what changed"), elementWith("blockquote", `“${update.evidence}”`));
    const source = elementWith("a", "View meeting excerpt");
    source.href = viewURL("meeting", update.event_id);
    evidence.append(source);
    for (const dependency of update.dependencies ?? []) {
      const state = document.createElement("p");
      const link = elementWith("a", dependency.body);
      link.href = viewURL("board", dependency.event_id);
      state.append(link, " marked resolved at ", dateTime(dependency.resolved_at));
      evidence.append(state);
    }
    row.append(label, elementWith("p", update.body), evidence);
    return row;
  }));
}

async function refresh() {
  if (!runId || fetching) return;
  fetching = true;
  try {
    const next = await api(`/api/demos/${runId}`);
    const signature = JSON.stringify(next);
    if (signature !== lastState) {
      approvalIds = new Set(next.approvals.map(item => item.id));
      renderTaskStatus(next);
      if (view === "meeting") renderMeeting(next);
      if (view === "board") renderBoard(next);
      if (view === "followups") renderFollowups(next);
      lastState = signature;
    }
    showError();
  } finally {
    fetching = false;
  }
}

async function openRun(moveFocus = false) {
  await refresh();
  element("intro").hidden = true;
  element("run").hidden = false;
  element(view).hidden = false;
  for (const link of element("views").querySelectorAll("a")) {
    link.href = viewURL(link.dataset.view);
    if (link.dataset.view === view) link.setAttribute("aria-current", "page");
  }
  element("open-release-board").href = viewURL("board");
  element("open-followups").href = viewURL("followups");
  if (moveFocus) element(view).querySelector("h1").focus();
  const source = document.getElementById(location.hash.slice(1));
  if (source && element(view).contains(source)) source.focus();
  void revealVoice();
  if (view === "followups") {
    window.setInterval(() => {
      if (!document.hidden) refresh().catch(showError);
    }, 800);
  }
}

start.addEventListener("click", async () => {
  start.disabled = true;
  showError();
  try {
    const result = await api("/api/demos", "POST");
    runId = result.id;
    view = "meeting";
    history.replaceState(null, "", viewURL(view));
    await openRun(true);
  } catch (error) {
    showError(error);
  } finally {
    start.disabled = false;
  }
});

start.disabled = false;
if (runId) openRun().catch(showError);
