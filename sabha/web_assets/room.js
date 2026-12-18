import { SILENCE_MS, SpeechTurns, speechWav } from "./turn-detection.mjs";
import { ReplyPlayback } from "./reply-playback.mjs";
import { LIVE_REPLY_TYPE, voiceEvents } from "./live-voice.mjs";
import { brandGlyph, brandKinds } from "./brand-glyph.js";
import { nextTeammateTurn, placeActions, spokenSince, trackerName } from "./room-logic.mjs";
import { createRoomLive } from "./room-live.mjs";
import { initTour } from "./tour.js";

const element = id => document.getElementById(id);
const speaker = element("speaker");
const transcript = element("transcript");
const message = element("message");
const mic = element("mic");
const feedback = element("feedback");
const speechStatus = element("speech-status");
const spoken = element("spoken");
const play = element("play-reply");
const mode = element("meeting-mode");
const startMeeting = element("start-meeting");
const leaveRoom = element("leave-room");
const meetingPanel = element("meeting-panel");
const panelToggle = element("panel-toggle");
const followupTab = element("followups-tab");
const actionsTab = element("actions-tab");
const panelTabs = [element("transcript-tab"), element("notes-tab"), actionsTab, followupTab, element("people-tab")];
const TEAMMATE_PAUSE_MS = 900;
const LIVE_SILENCE_MS = 12000;   // on a live call a person gets longer to think before the round moves on
const ENDED = {
  time: "That call reached its time limit. Tap the mic to rejoin.",
  lost: "The call lost its connection. Tap the mic to rejoin.",
};
const ACTIVITY = { idle: "Listening", listening: "Hearing you", thinking: "Sabha AI is thinking", speaking: "Sabha AI speaking" };
const parameters = new URLSearchParams(location.search);
const voiceTiming = parameters.get("voiceTiming") === "1";
const workspaceRoom = parameters.get("room");
const demoRun = parameters.get("demoRun");
if (workspaceRoom) {
  element("new-room").hidden = true;
  element("admin-link").href = demoRun ? `/admin?${new URLSearchParams({ run: demoRun })}#meetings` : "/admin#meetings";
  element("admin-link-label").textContent = "Meeting library";
}
if (demoRun) element("speaker-controls").hidden = true;
// Whether this room can be a live voice call: only a demo run, and only where the server and the browser both can.
const liveSupport = demoRun
  ? fetch("/api/demo/realtime").then(response => (response.ok ? response.json() : {}))
    .then(result => Boolean(result.available && window.RTCPeerConnection && navigator.mediaDevices?.getUserMedia), () => false)
  : Promise.resolve(false);
let tour = null;
let liveUi = false;
let live = null;
let liveStarting = false;
let teammateSpeaking;
// In the call layout the standup is run by the call. The typed route (Start in chat, or a typed message with no
// call) is a choice the visitor makes, and only then do the teammates take their turns through the server.
let typedRoute = Boolean(demoRun) && sessionStorage.getItem(`sabhaTypedRoute:${demoRun}`) === "1";
let refreshing = false;
let refreshAgain = false;
let room;
let followupsEnabled = false;
let refreshingFollowups = false;
let leftRoom = false;
let busy = false;
let microphone;
let joining = false;
let activeSpeaker;
const audioQueue = [];
let draining = false;
let pending;
let spokenReplies = sessionStorage.getItem("sabhaSpokenReplies") !== "off";   // off for a live call: Sabha is on the call
let attendance = new Set();
let silenceTimer;
let speechOnset = 0;
let liveReply;
let visitor;
let thinking;
let playingId = null;
let teammateTimer;
let floorFailure;
let lastError;
const attemptedTurns = new Set();
const turnEvents = new Map();
const playback = new ReplyPlayback(controls);

const lastPosition = state => state?.messages.at(-1)?.position ?? 0;
const lastSpoken = state => spokenSince(state, 0).at(-1);
const needsJoin = () => Boolean(demoRun) && !visitor;

function scopedURL(path) {
  if (!demoRun) return path;
  const url = new URL(path, location.origin);
  url.searchParams.set("demoRun", demoRun);
  return url.href;
}

async function roomFetch(path, options, timing) {
  const response = await fetch(scopedURL(path), options);
  if (timing) timing.roomServer = response.headers.get("Server-Timing");
  if (!response.ok) {
    const detail = (await response.json().catch(() => ({}))).detail;
    const error = new Error(typeof detail === "string" ? detail : "Sabha AI couldn’t complete the request. Try again.");
    error.status = response.status;
    throw error;
  }
  return response;
}

async function api(path, options, timing) {
  return (await roomFetch(path, options, timing)).json();
}

const inCall = () => Boolean(live?.active);
function chooseTypedRoute(on) {
  typedRoute = on;
  if (demoRun) sessionStorage.setItem(`sabhaTypedRoute:${demoRun}`, on ? "1" : "0");
}
// The live call is used when the room can have one and the meeting is run by Sabha AI. Transcribe mode keeps the
// chain microphone, because Sabha AI stays silent there.
const useLive = () => liveUi && mode.value === "facilitator";

function controls() {
  const sending = busy || draining || audioQueue.length > 0;
  const transcribing = room?.meeting?.mode === "transcribe";
  const joined = !leftRoom && Boolean(microphone || inCall() || room?.meeting || room?.standup?.active);
  const unjoined = needsJoin();
  element("join-form").hidden = !unjoined || !room;
  element("send").disabled = sending || !room || leftRoom || Boolean(activeSpeaker) || unjoined;
  message.disabled = !room || leftRoom || unjoined;
  element("new-room").disabled = sending || joining || Boolean(activeSpeaker);
  speaker.disabled = joining || !room || leftRoom || Boolean(activeSpeaker);
  const calling = useLive() || inCall();
  const listening = calling ? inCall() && !live.muted : Boolean(microphone);
  mic.disabled = joining || liveStarting || !room || unjoined || !navigator.mediaDevices?.getUserMedia
    || (!calling && !window.AudioWorkletNode) || (!room.meeting && !microphone && !inCall() && attendance.size === 0);
  element("mic-label").textContent = calling ? (inCall() ? (live.muted ? "Unmute" : "Mute") : "Join with mic")
    : microphone ? "Mute mic" : joined ? "Unmute mic" : "Join with mic";
  const micIcon = `/assets/icons.svg#${calling && inCall() && live.muted ? "mic-off" : "mic"}`;
  if (element("mic-symbol").getAttribute("href") !== micIcon) element("mic-symbol").setAttribute("href", micIcon);
  mic.setAttribute("aria-pressed", String(listening));
  mic.dataset.muted = String(calling && inCall() && live.muted);
  element("mic-state").textContent = playback.playing ? "Sabha AI speaking"
    : calling ? (liveStarting ? "Connecting…" : !inCall() ? "Mic off" : live.muted ? "Muted" : ACTIVITY[live.activity])
    : activeSpeaker ? "Hearing you" : playback.active ? "Preparing speech" : microphone ? "Listening" : "Mic off";
  element("mic-state").dataset.live = String(listening);
  element("room-status").textContent = leftRoom ? "You left the meeting" : joined ? "In meeting" : "Ready to join";
  element("room-status").dataset.live = String(joined);
  leaveRoom.disabled = !joined || (joining && !liveStarting);
  element("live-caption").hidden = !(liveUi && (inCall() || liveStarting));
  spoken.hidden = liveUi;
  play.hidden = liveUi;
  element("capture-note").hidden = liveUi;
  mode.disabled = sending || joining || !room || Boolean(room.meeting) || Boolean(room.standup?.active);
  startMeeting.disabled = unjoined || (leftRoom ? sending || joining : mode.disabled || attendance.size === 0);
  startMeeting.hidden = Boolean(room?.meeting) && !leftRoom;
  element("start-meeting-label").textContent = leftRoom ? "Rejoin in chat" : "Start in chat";
  spoken.disabled = transcribing || leftRoom;
  element("spoken-label").textContent = spokenReplies && !transcribing ? "Spoken replies on" : "Spoken replies off";
  spoken.setAttribute("aria-pressed", String(spokenReplies && !transcribing));
  play.disabled = transcribing || leftRoom || (!playback.active && !lastSpoken(room));
  element("play-label").textContent = playback.active ? "Stop reply" : "Play last reply";
  element("play-symbol").setAttribute("href", playback.active ? "/assets/icons.svg#stop" : "/assets/icons.svg#play");
  const activity = inCall() ? live.activity : "idle";
  for (const tile of element("participants").children) {
    const agent = tile.dataset.agent === "true";
    const voice = playback.playing && (agent ? playingId === null : tile.dataset.participant === playingId);
    const onCall = inCall() && !live.muted && activity === "listening" && tile.dataset.participant === visitor;
    tile.dataset.speaking = String(voice || onCall || (agent && activity === "speaking")
      || (!agent && (tile.dataset.participant === activeSpeaker || tile.dataset.participant === teammateSpeaking)));
    tile.dataset.thinking = String((agent && activity === "thinking") || (Boolean(thinking) && tile.dataset.participant === thinking));
    const state = tile.querySelector(".tile-state");
    if (state && tile.dataset.state !== undefined) state.textContent = tile.dataset.thinking === "true" ? "Thinking…" : tile.dataset.state;
  }
  scheduleSilence();
  scheduleTeammate();
}

function scheduleTeammate() {
  clearTimeout(teammateTimer);
  const next = nextTeammateTurn(room, attemptedTurns);
  const waits = liveUi && !inCall() && !typedRoute;
  const idle = room && !leftRoom && !waits && !busy && !draining && !audioQueue.length && !activeSpeaker
    && !playback.active && !thinking && !joining && !liveStarting && !needsJoin() && (!inCall() || live.activity === "idle");
  if (!next || !idle) return;
  teammateTimer = setTimeout(() => void (inCall() ? takeLiveTeammateTurn(next) : takeTeammateTurn(next)), TEAMMATE_PAUSE_MS);
}

// On a live call the server writes the teammate's line and saves it; Sabha AI, who is on the call, hears it and
// decides for herself what to do, so nothing is asked of the server's own facilitator.
async function takeLiveTeammateTurn({ participantId, key }) {
  attemptedTurns.add(key);
  const eventId = turnEvents.get(key) ?? crypto.randomUUID();
  turnEvents.set(key, eventId);
  const name = room.participants.find(person => person.id === participantId)?.name ?? "A teammate";
  const call = live;
  busy = true;
  thinking = participantId;
  floorFailure = undefined;
  feedback.textContent = `${name} is thinking…`;
  controls();
  try {
    await call.teammateLine(participantId, eventId);
    const next = await api(`/api/rooms/${room.id}`);
    render(next);
    feedback.textContent = "";
    const entry = next.messages.find(line => line.id === eventId);
    if (entry && call.active) {
      thinking = undefined;
      teammateSpeaking = participantId;
      controls();
      // A teammate with a voice is played through the page, with the microphone held so the call does not hear it.
      const voiced = (next.voiced_participants ?? []).includes(participantId);
      if (voiced) {
        // Fetching the line took time, and Sabha may have started talking in it: wait until she has stopped.
        await call.whenIdle();
        if (call.active) {
          call.setHeld(true);
          try { await playReply(entry); } finally { call.setHeld(false); }
        }
      }
      await call.hear(name, entry.body, { read: !voiced });
    }
  } catch (error) {
    if (call.active) {
      feedback.textContent = error.message;
      floorFailure = { key, name, retry: error.status !== 429 && error.status !== 409, position: lastPosition(room) };
    }
  } finally {
    busy = false;
    thinking = undefined;
    teammateSpeaking = undefined;
    renderFloorNote();
    controls();
  }
}

async function takeTeammateTurn({ participantId, key }) {
  attemptedTurns.add(key);
  const eventId = turnEvents.get(key) ?? crypto.randomUUID();
  turnEvents.set(key, eventId);
  const name = room.participants.find(person => person.id === participantId)?.name ?? "A teammate";
  thinking = participantId;
  floorFailure = undefined;
  const ok = await submit(`/api/rooms/${room.id}/teammates/${participantId}/turn`, {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ event_id: eventId }),
  }, `${name} is thinking…`);
  thinking = undefined;
  if (!ok) floorFailure = { key, name, retry: lastError?.status !== 429 && lastError?.status !== 409, position: lastPosition(room) };
  renderFloorNote();
  controls();
}

function renderFloorNote() {
  const note = element("floor-note");
  note.hidden = !floorFailure;
  if (!floorFailure) return;
  element("floor-note-text").textContent = floorFailure.retry ? `${floorFailure.name} couldn’t answer just now.` : "";
  element("floor-retry").hidden = !floorFailure.retry;
  note.hidden = !floorFailure.retry;
}

element("floor-retry").addEventListener("click", () => {
  if (!floorFailure) return;
  attemptedTurns.delete(floorFailure.key);
  floorFailure = undefined;
  feedback.textContent = "";
  renderFloorNote();
  controls();
});

function scheduleSilence() {
  clearTimeout(silenceTimer);
  const calling = inCall();
  if (room?.meeting?.mode !== "facilitator" || !room.standup?.active || room.standup.waiting || room.standup.held_for_update
      || leftRoom || joining || busy || draining || audioQueue.length || activeSpeaker || playback.active
      || (calling ? live.muted || live.activity !== "idle" : !microphone || (spokenReplies && speechStatus.textContent))) return;
  const position = room.messages.at(-1)?.position ?? 0;
  silenceTimer = setTimeout(() => {
    if (calling) {
      void live.quiet(position).catch(error => { feedback.textContent = error.message; });
      return;
    }
    void submit(`/api/rooms/${room.id}/silence`, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ after_position: position }),
    }, "Checking who’s up next…");
  }, calling ? LIVE_SILENCE_MS : SILENCE_MS);
}

function beginMeeting() {
  if (leftRoom) {
    leftRoom = false;
    controls();
    return;
  }
  if (!room || room.meeting || busy || !attendance.size) return;
  return submit(`/api/rooms/${room.id}/start`, {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ mode: mode.value, present_ids: [...attendance] }),
  }, mode.value === "facilitator" ? "Starting standup…" : "Starting transcription…");
}

startMeeting.addEventListener("click", () => {
  if (liveUi) chooseTypedRoute(true);
  if (spokenReplies && mode.value === "facilitator") void enablePlayback();
  void beginMeeting();
});

leaveRoom.addEventListener("click", () => {
  leftRoom = true;
  audioQueue.length = 0;
  live?.stop();
  stopMic();
  stopReply();
  feedback.textContent = "";
  speechStatus.textContent = "";
  startMeeting.focus();
});

function setPanel(open, restoreFocus = true) {
  document.body.dataset.panel = open ? "open" : "closed";
  meetingPanel.inert = !open;
  element("panel-scrim").hidden = !open;
  panelToggle.setAttribute("aria-expanded", String(open));
  if (open) {
    element("panel-close").focus({ preventScroll: true });
    transcript.scrollTop = transcript.scrollHeight;
  } else if (restoreFocus) panelToggle.focus({ preventScroll: true });
}

panelToggle.addEventListener("click", () => {
  if (liveUi) {
    setPanel(document.body.dataset.panel !== "open");
    return;
  }
  meetingPanel.hidden = !meetingPanel.hidden;
  panelToggle.setAttribute("aria-expanded", String(!meetingPanel.hidden));
});
element("panel-close").addEventListener("click", () => setPanel(false));
element("panel-scrim").addEventListener("click", () => setPanel(false));
document.addEventListener("keydown", event => {
  if (event.key === "Escape" && liveUi && document.body.dataset.panel === "open") setPanel(false);
});

// The page becomes a call: the panel slides over from the Chat button instead of sitting beside the stage.
function enterLiveUi() {
  document.body.dataset.liveUi = "";
  element("panel-head").hidden = false;
  element("panel-label").textContent = "Chat";
  element("panel-symbol").setAttribute("href", "/assets/icons.svg#chat");
  spokenReplies = false;
  setPanel(false, false);
}

function selectPanel(tab) {
  for (const button of panelTabs) {
    const selected = button === tab;
    button.setAttribute("aria-selected", String(selected));
    button.tabIndex = selected ? 0 : -1;
    element(button.getAttribute("aria-controls")).hidden = !selected;
  }
  if (tab.id === "transcript-tab") transcript.scrollTop = transcript.scrollHeight;
}

for (const tab of panelTabs) {
  tab.addEventListener("click", () => selectPanel(tab));
  tab.addEventListener("keydown", event => {
    const tabs = panelTabs.filter(button => !button.hidden);
    const index = tabs.indexOf(tab);
    const target = event.key === "Home" ? tabs[0] : event.key === "End" ? tabs.at(-1)
      : event.key === "ArrowLeft" ? tabs[(index - 1 + tabs.length) % tabs.length]
      : event.key === "ArrowRight" ? tabs[(index + 1) % tabs.length] : null;
    if (!target) return;
    event.preventDefault();
    target.focus();
    selectPanel(target);
  });
}

async function enablePlayback() {
  try {
    await playback.unlock();
  } catch {
    speechStatus.textContent = "Couldn’t enable audio. Select Play last reply to try again.";
    return false;
  }
  return true;
}

function reportVoiceTiming(timing, outcome) {
  if (!timing) return;
  const ms = (start, end) => end === undefined || start === undefined ? null : Math.round(end - start);
  console.info("Sabha AI voice timing", {
    eventId: timing.eventId, endpoint: timing.endpoint, outcome,
    turnDetectionMs: ms(timing.lastVoiced, timing.completed),
    requestQueueMs: ms(timing.completed, timing.submitted),
    transcriptAndReplyMs: ms(timing.submitted, timing.replyReady),
    speechToPlaybackStartMs: ms(timing.firstClip ?? timing.replyReady, timing.audioStarted),
    voiceEndToPlaybackStartMs: ms(timing.lastVoiced, timing.audioStarted),
    roomServer: timing.roomServer, ttsServer: timing.ttsServer,
  });
}

async function playReply(entry, timing) {
  if (!entry || activeSpeaker || leftRoom || room?.meeting?.mode === "transcribe") {
    reportVoiceTiming(timing, "playback_skipped");
    return false;
  }
  speechStatus.textContent = "";
  playingId = entry.participant_id ?? null;
  try {
    const played = await playback.play(scopedURL(`/api/rooms/${room.id}/messages/${entry.id}/speech`), timing,
      () => reportVoiceTiming(timing, "playback_started"));
    if (!played && !timing?.audioStarted) reportVoiceTiming(timing, "playback_cancelled");
    return played;
  } catch (error) {
    reportVoiceTiming(timing, "playback_failed");
    speechStatus.textContent = error.message;
    return false;
  } finally {
    playingId = null;
    controls();
  }
}

async function playLines(lines, timing) {
  const onset = speechOnset;
  for (const [index, entry] of lines.entries()) {
    if (speechOnset !== onset || leftRoom || !spokenReplies) return;
    if (!await playReply(entry, index === 0 ? timing : null)) return;
  }
}

function stopReply() {
  if (liveReply) {
    liveReply.interrupted = true;
    if (liveReply.committed) liveReply.controller.abort();
  }
  playback.stop();
}

spoken.addEventListener("click", async () => {
  spokenReplies = !spokenReplies;
  sessionStorage.setItem("sabhaSpokenReplies", spokenReplies ? "on" : "off");
  speechStatus.textContent = "";
  controls();
  if (spokenReplies) {
    if (await enablePlayback() && spokenReplies) void playReply(lastSpoken(room));
  } else stopReply();
});

play.addEventListener("click", async () => {
  if (playback.active) stopReply();
  else if (await enablePlayback()) void playReply(lastSpoken(room));
});

function list(target, entries) {
  target.replaceChildren(...entries.map(text => {
    const item = document.createElement("li");
    item.textContent = text;
    return item;
  }));
}

function renderParticipants() {
  const next = room.standup?.active ? room.standup.remaining[0] : null;
  element("participants").dataset.crowd = String(room.participants.length > 3);
  element("participants").replaceChildren(...[...room.participants, { name: "Sabha AI" }].map(person => {
    const tile = document.createElement("li");
    tile.dataset.active = String(person.name === next);
    tile.dataset.agent = String(!person.id);
    if (person.id) tile.dataset.participant = person.id;
    tile.dataset.absent = String(Boolean(person.id && !attendance.has(person.id)));
    const avatar = document.createElement("span");
    avatar.className = "avatar";
    avatar.setAttribute("aria-hidden", "true");
    if (person.id) avatar.textContent = person.name[0];
    else avatar.append(element("agent-avatar").content.cloneNode(true));
    const name = document.createElement("strong");
    name.textContent = person.id && person.id === visitor ? `${person.name} (you)` : person.name;
    const state = document.createElement("span");
    state.className = "tile-state";
    const caption = document.createElement("div");
    caption.className = "tile-caption";
    caption.append(name);
    if (person.kind === "teammate") {
      const role = document.createElement("small");
      role.className = "role";
      role.textContent = person.role ?? "Teammate";
      const badge = document.createElement("small");
      badge.className = "badge";
      badge.textContent = "Simulated teammate";
      caption.append(role, badge);
    }
    if (person.id && !room.meeting && !room.standup?.active) {
      const label = document.createElement("label");
      label.className = "attendance";
      const check = document.createElement("input");
      check.type = "checkbox";
      check.checked = attendance.has(person.id);
      check.setAttribute("aria-label", `${person.name} present`);
      check.addEventListener("change", () => {
        if (check.checked) attendance.add(person.id);
        else attendance.delete(person.id);
        tile.dataset.absent = String(!check.checked);
        renderPeopleCount();
        controls();
      });
      label.append(check, "Present");
      caption.append(label);
    } else {
      state.textContent = !person.id ? (room.meeting?.mode === "transcribe" ? "Transcribing" : "Facilitator")
        : room.meeting && !attendance.has(person.id) ? "Absent" : person.name === next ? "Up next" : "Present";
      tile.dataset.state = state.textContent;
      caption.append(state);
    }
    tile.append(avatar, caption);
    return tile;
  }));
}

function renderPeopleCount() {
  const count = attendance.size;
  element("people-count").textContent = `${count} present`;
  list(element("people-list"), [
    ...room.participants.map(person => [person.name, person.kind === "teammate" ? `${person.role ?? "Teammate"} · Simulated teammate` : null,
      attendance.has(person.id) ? "Present" : "Absent"].filter(Boolean).join(" · ")),
    `Sabha AI · ${room.meeting?.mode === "transcribe" ? "Transcribing" : "Facilitator"}`,
  ]);
}

function renderNotes() {
  const blockers = (room.standup?.updates ?? []).filter(update => update.blocker && !update.blocker_event_id)
    .map(update => `${update.speaker} · ${update.blocker}`);
  const notes = room.notes ?? [];
  blockers.push(...notes.filter(note => note.kind === "blocker").map(note => note.body));
  list(element("blockers"), blockers.length ? blockers : ["No blockers logged"]);
  const meetingNotes = notes.filter(note => note.kind === "note").map(note => note.body);
  list(element("notes"), meetingNotes.length ? meetingNotes : ["No notes saved"]);
}

function actionCard(action, { compact = false } = {}) {
  const payload = action.payload;
  const item = document.createElement("li");
  item.className = compact ? "" : "action-card";
  const created = payload.created !== false && !payload.duplicate;
  const name = trackerName(payload.tracker ?? "ticket");
  item.setAttribute("role", "group");
  item.setAttribute("aria-label", `${created ? "Ticket created" : "Existing ticket"} ${payload.key} in ${name}`);
  const head = document.createElement("div");
  head.className = "action-head";
  head.dataset.tracker = payload.tracker;
  if (brandKinds.has(payload.tracker)) head.append(brandGlyph(payload.tracker));
  head.append(created ? `Sabha AI created a ${name} ticket` : `Sabha AI found this ${name} ticket already exists`);
  const title = document.createElement("div");
  title.className = "action-title";
  const key = document.createElement("a");
  key.className = "action-key";
  key.href = payload.url ?? "#";
  key.target = "_blank";
  key.rel = "noopener noreferrer";
  key.textContent = payload.key;
  title.append(key, ` · ${payload.title}`);
  const facts = document.createElement("dl");
  facts.className = "action-facts";
  for (const [label, value] of [["Project", payload.project], ["Assignee", payload.owner], ["Status", payload.status]]) {
    if (!value) continue;
    const row = document.createElement("div");
    const term = document.createElement("dt");
    term.textContent = label;
    const detail = document.createElement("dd");
    detail.textContent = value;
    row.append(term, detail);
    facts.append(row);
  }
  item.append(head, title, facts);
  return item;
}

function renderActions() {
  const actions = (room.actions ?? []).filter(action => action.payload?.key);
  actionsTab.hidden = !demoRun && !actions.length;
  element("action-count").textContent = actions.length ? ` (${actions.length})` : "";
  element("actions-empty").hidden = actions.length > 0;
  element("actions-list").replaceChildren(...actions.map(action => actionCard(action, { compact: true })));
}

function renderFollowups() {
  const entries = room.followups ?? [];
  followupTab.hidden = !followupsEnabled && !entries.length;
  element("followup-count").textContent = entries.length ? ` (${entries.length})` : "";
  element("followups-empty").hidden = entries.length > 0;
  element("followups").replaceChildren(...entries.map(entry => {
    const row = document.createElement("li");
    const author = document.createElement("strong");
    author.textContent = "Sabha AI";
    const timestamp = document.createElement("time");
    timestamp.dateTime = entry.created_at;
    timestamp.textContent = new Date(entry.created_at).toLocaleString([], { dateStyle: "medium", timeStyle: "short" });
    const body = document.createElement("p");
    body.textContent = entry.body;
    const excerpt = document.createElement("blockquote");
    excerpt.textContent = entry.evidence;
    const source = document.createElement("button");
    source.type = "button";
    source.className = "followup-source";
    source.textContent = "View in transcript";
    source.addEventListener("click", () => {
      selectPanel(panelTabs[0]);
      element(`utterance-${entry.event_id}`)?.focus();
    });
    row.append(author, timestamp, body, excerpt, source);
    if (entry.dependencies?.length) {
      const details = document.createElement("details");
      const summary = document.createElement("summary");
      summary.textContent = "Resolved dependencies";
      details.append(summary);
      for (const dependency of entry.dependencies) {
        const evidence = document.createElement("div");
        const link = document.createElement("a");
        link.className = "followup-source";
        link.href = `/?${new URLSearchParams({ room: dependency.room_id })}#utterance-${dependency.event_id}`;
        link.textContent = dependency.body;
        const quote = document.createElement("blockquote");
        quote.textContent = dependency.evidence;
        evidence.append(link, quote);
        details.append(evidence);
      }
      row.append(details);
    }
    return row;
  }));
}

async function refreshFollowups() {
  if (!followupsEnabled || !room || busy || document.hidden || refreshingFollowups) return;
  const roomId = room.id;
  refreshingFollowups = true;
  try {
    const next = await api(`/api/rooms/${roomId}/followups`);
    if (room?.id !== roomId || busy) return;
    if (JSON.stringify(room.notes) !== JSON.stringify(next.notes)) {
      room.notes = next.notes;
      renderNotes();
    }
    if ((room.followups?.length ?? 0) !== next.followups.length) {
      room.followups = next.followups;
      renderFollowups();
    }
  } catch {
    // A later poll or reload can read the persisted follow-ups.
  } finally {
    refreshingFollowups = false;
  }
}

function render(next) {
  const previous = speaker.value;
  if (next.id !== room?.id) {
    attendance = new Set(next.participants.map(person => person.id));
    leftRoom = false;
  }
  room = next;
  if (next.followups_enabled !== undefined) followupsEnabled = next.followups_enabled;
  if (room.title) element("room-title").textContent = room.title;
  if (room.meeting) {
    mode.value = room.meeting.mode;
    attendance = new Set(room.meeting.present_ids);
  }
  const speakers = demoRun ? room.participants.filter(person => person.id === visitor)
    : room.meeting ? room.participants.filter(person => attendance.has(person.id)) : room.participants;
  speaker.replaceChildren(...speakers.map(person => new Option(person.name, person.id)));
  if (speakers.some(person => person.id === previous)) speaker.value = previous;
  const actions = (room.actions ?? []).filter(action => action.payload?.key);
  const placed = placeActions(room.messages, actions);
  transcript.replaceChildren(...room.messages.flatMap(entry => {
    const row = document.createElement("li");
    row.id = `utterance-${entry.id}`;
    row.tabIndex = -1;
    row.dataset.source = entry.source;
    const meta = document.createElement("div");
    meta.className = "message-meta";
    const name = document.createElement("strong");
    name.textContent = entry.source === "agent" ? "Sabha AI" : entry.speaker;
    const source = document.createElement("small");
    if (entry.source === "microphone") source.textContent = "Voice";
    else if (entry.source === "teammate") source.textContent = "Simulated teammate";
    meta.append(name, source);
    const body = document.createElement("p");
    body.className = "message-body";
    body.textContent = entry.body;
    row.append(meta, body);
    return [row, ...(placed.after.get(entry.id) ?? []).map(action => actionCard(action))];
  }).concat(placed.loose.map(action => actionCard(action))));
  element("empty").hidden = room.messages.length !== 0;
  transcript.scrollTop = transcript.scrollHeight;
  const standup = room.standup;
  const yourTurn = Boolean(visitor) && standup?.active && !standup.waiting
    && room.participants.find(person => person.name === standup.remaining[0])?.id === visitor;
  const stageStatus = room.meeting?.mode === "transcribe" ? "Transcribing only"
    : standup?.waiting ? `Still waiting for ${standup.remaining.join(", ")}`
    : standup?.active ? `Up next · ${standup.remaining[0]}${yourTurn ? " (you)" : ""}`
    : standup?.remaining.length ? `Ended · Missing ${standup.remaining.join(", ")}`
    : standup ? "Standup complete" : "Waiting to start";
  element("standup-state").textContent = stageStatus;
  element("stage-caption").textContent = yourTurn ? `${stageStatus} · type your update or unmute the mic` : stageStatus;
  const teammates = room.participants.filter(person => person.kind === "teammate").map(person => person.name);
  if (teammates.length) {
    element("join-intro").textContent = `You’ll meet ${teammates.join(", ")} (simulated teammates) and Sabha AI, who runs the meeting. Pick the name they’ll see.`;
  }
  if (floorFailure && floorFailure.position !== lastPosition(room)) floorFailure = undefined;
  renderFloorNote();
  renderParticipants();
  renderPeopleCount();
  renderNotes();
  renderActions();
  renderFollowups();
  controls();
  tour?.sync({ room, visitor });
}

async function createRoom(restore = false) {
  stopReply();
  speechStatus.textContent = "";
  live?.stop();
  stopMic();
  selectPanel(panelTabs[0]);
  busy = true;
  controls();
  try {
    const previous = workspaceRoom || (restore && (parameters.get("demoRoom") || sessionStorage.getItem("sabhaRoom")));
    let next;
    if (previous) {
      try { next = await api(`/api/rooms/${previous}`); }
      catch (error) {
        if (workspaceRoom && error.status === 404) throw new Error("Open this room from its workspace’s meeting library.");
        if (error.status !== 404) throw error;
      }
    }
    next ??= await api("/api/rooms", { method: "POST" });
    if (!workspaceRoom) {
      sessionStorage.setItem("sabhaRoom", next.id);
      const url = new URL(location.href);
      url.searchParams.set("demoRoom", next.id);
      history.replaceState(null, "", url);
    }
    pending = undefined;
    render(next);
    const remembered = demoRun && sessionStorage.getItem(`sabhaVisitor:${demoRun}`);
    if (remembered && !visitor) await joinAs(remembered).catch(() => sessionStorage.removeItem(`sabhaVisitor:${demoRun}`));
    const source = restore && element(location.hash.slice(1));
    if (source && transcript.contains(source)) {
      selectPanel(panelTabs[0]);
      source.focus();
    } else if (restore && next.followups?.length) selectPanel(followupTab);
    feedback.textContent = "";
  } catch (error) {
    feedback.textContent = error.message;
  } finally {
    busy = false;
    controls();
  }
}

function requestSpokenTurn(path, options, timing) {
  const turn = { controller: new AbortController(), interrupted: false, committed: false };
  liveReply = turn;
  speechStatus.textContent = "";
  return new Promise((resolve, reject) => {
    async function read() {
      const response = await roomFetch(path, { ...options, headers: { ...options.headers, Accept: LIVE_REPLY_TYPE },
        signal: turn.controller.signal }, timing);
      if (!response.body || !response.headers.get("Content-Type")?.startsWith(LIVE_REPLY_TYPE)) {
        resolve({ snapshot: await response.json(), streamed: false });
        return;
      }
      let output;
      let started = false;
      const clips = new ReadableStream({
        start(controller) { output = controller; },
        cancel() { output = null; },
      });
      try {
        for await (const event of voiceEvents(response)) {
          if (event.type === "reply") {
            turn.committed = true;
            if (timing) timing.roomServer = event.reply.server_timing;
            resolve({ snapshot: event.reply.room, streamed: event.streamed });
            if (turn.interrupted) return;
          } else if (event.type === "error") {
            throw new Error(event.detail);
          } else if (event.type === "audio" && !turn.interrupted && liveReply === turn && spokenReplies && !leftRoom) {
            if (!started) {
              started = true;
              if (timing) timing.firstClip = performance.now();
              void playback.playClips(clips, timing, () => reportVoiceTiming(timing, "playback_started")).catch(error => {
                void clips.cancel().catch(() => {});
                if (!turn.interrupted && liveReply === turn) speechStatus.textContent = error.message;
              });
            }
            output?.enqueue(Uint8Array.from(atob(event.mp3), byte => byte.charCodeAt(0)));
          } else if (event.type === "speech_error" && !turn.interrupted && liveReply === turn) {
            speechStatus.textContent = event.detail;
          }
        }
        if (!turn.committed) throw new Error("The meeting reply was interrupted. Try again.");
      } finally {
        output?.close();
      }
    }
    void read().catch(error => {
      if (!turn.committed) reject(error);
      else if (!turn.interrupted && liveReply === turn) speechStatus.textContent = error.message;
    }).finally(() => {
      if (liveReply === turn) liveReply = undefined;
      controls();
    });
  });
}

async function submit(path, options, status, timing, canStream = false) {
  busy = true;
  feedback.textContent = status;
  controls();
  try {
    const before = lastPosition(room);
    const previousOnset = speechOnset;
    lastError = undefined;
    if (timing) timing.submitted = performance.now();
    const { snapshot, streamed } = canStream && spokenReplies && room.meeting?.mode !== "transcribe"
      ? await requestSpokenTurn(path, options, timing)
      : { snapshot: await api(path, options, timing), streamed: false };
    render(snapshot);
    if (timing) timing.replyReady = performance.now();
    feedback.textContent = "";
    const lines = spokenSince(room, before);
    if (lines.length) {
      if (!spokenReplies) reportVoiceTiming(timing, "chat_only");
      else if (speechOnset !== previousOnset) reportVoiceTiming(timing, "playback_superseded");
      else if (!streamed) void playLines(lines, timing);
    } else reportVoiceTiming(timing, "no_reply");
    return true;
  } catch (error) {
    lastError = error;
    reportVoiceTiming(timing, "turn_failed");
    feedback.textContent = error.message;
    return false;
  } finally {
    busy = false;
    controls();
    if (!draining) void drainAudio();
  }
}

async function joinAs(name) {
  const joined = await api(`/api/demos/${encodeURIComponent(demoRun)}/join`, {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ name }),
  });
  visitor = joined.participant_id;
  sessionStorage.setItem(`sabhaVisitor:${demoRun}`, name);
  attendance.add(visitor);
  render(await api(`/api/rooms/${room.id}`));
  speaker.value = visitor;
  controls();
}

element("join-form").addEventListener("submit", async event => {
  event.preventDefault();
  const error = element("join-error");
  const button = element("join-submit");
  error.textContent = "";
  button.disabled = true;
  try {
    await joinAs(element("join-name").value);
    message.focus();
  } catch (failure) {
    error.textContent = failure.message;
  } finally {
    button.disabled = false;
  }
});

element("composer").addEventListener("submit", async event => {
  event.preventDefault();
  const text = message.value.trim();
  if (!text || !room || leftRoom || busy || draining || activeSpeaker) return;
  if (inCall()) {
    await typeToCall(text);
    return;
  }
  if (liveUi) chooseTypedRoute(true);
  if (spokenReplies && room.meeting?.mode !== "transcribe") void enablePlayback();
  if (pending?.text !== text || pending?.participant_id !== speaker.value) {
    pending = { event_id: crypto.randomUUID(), participant_id: speaker.value, text };
  }
  if (await submit(`/api/rooms/${room.id}/messages`, {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(pending),
  }, "Sending…", undefined, true)) {
    message.value = "";
    pending = undefined;
  }
});

// Typed on a live call: saved as theirs first, then said to Sabha AI, who answers aloud.
async function typeToCall(text) {
  busy = true;
  feedback.textContent = "Sending…";
  controls();
  try {
    await live.typed(text);
    message.value = "";
    feedback.textContent = "";
    render(await api(`/api/rooms/${room.id}`));
  } catch (error) {
    feedback.textContent = error.message;
  } finally {
    busy = false;
    controls();
  }
}

function showCaption(who, text, final) {
  element("live-caption").dataset.empty = "false";
  element("live-speaker").textContent = `${who}:`;
  element("live-words").textContent = text;
  if (final) element("live-announce").textContent = `${who}: ${text}`;
}

function clearCaption() {
  element("live-caption").dataset.empty = "true";
  element("live-speaker").textContent = "";
  element("live-words").textContent = "Captions appear here.";
  element("live-announce").textContent = "";
}

// What the call saves or does on the server shows up in the room: read it again, one request at a time.
async function refreshRoom() {
  if (!room) return;
  if (refreshing) {
    refreshAgain = true;
    return;
  }
  refreshing = true;
  try {
    do {
      refreshAgain = false;
      const id = room.id;
      const next = await api(`/api/rooms/${id}`);
      if (room?.id === id) render(next);
    } while (refreshAgain);
  } catch {
    // The next change, or a reload, reads the room again.
  } finally {
    refreshing = false;
  }
}

function liveEnded(reason) {
  teammateSpeaking = undefined;
  clearCaption();
  if (ENDED[reason]) {
    leftRoom = true;   // the meeting waits, as it does after Leave, and the mic joins it again
    feedback.textContent = ENDED[reason];
  }
  controls();
}

function createLive() {
  const person = room.participants.find(entry => entry.id === visitor);
  return createRoomLive({
    base: `/api/demos/${encodeURIComponent(demoRun)}`, participantId: visitor, name: person?.name ?? "You",
    env: {
      RTCPeerConnection: window.RTCPeerConnection,
      getUserMedia: constraints => navigator.mediaDevices.getUserMedia(constraints),
      fetch: (...args) => fetch(...args),
      audio: element("live-audio"),
      setTimeout: (...args) => window.setTimeout(...args),
      clearTimeout: handle => window.clearTimeout(handle),
      randomUUID: () => crypto.randomUUID(),
    },
    handlers: {
      onActivity: () => controls(),
      onCaption: ({ speaker: who, text, final }) => showCaption(who, text, final),
      onChange: () => void refreshRoom(),
      onEnded: liveEnded,
      onError: error => { feedback.textContent = error.message; },
      onSaveError: error => { feedback.textContent = error.message; },
    },
  });
}

// The mic on a live call: the first tap joins, after that it mutes and unmutes.
async function liveMic() {
  if (inCall()) {
    live.setMuted(!live.muted);
    controls();
    return;
  }
  if (liveStarting || !room) return;
  liveStarting = true;
  leftRoom = false;
  chooseTypedRoute(false);
  attemptedTurns.clear();
  feedback.textContent = "";
  clearCaption();
  controls();
  void enablePlayback();   // a teammate with a voice is played through the page
  try {
    live = createLive();
    await live.start({ presentIds: [...attendance] });
    if (inCall()) render(await api(`/api/rooms/${room.id}`));
  } catch (error) {
    feedback.textContent = error.message;
  } finally {
    liveStarting = false;
    controls();
  }
}

async function drainAudio() {
  if (busy || draining || !audioQueue.length) return;
  draining = true;
  controls();
  try {
    while (!leftRoom && audioQueue.length) {
      const turn = audioQueue.shift();
      await submit(turn.path, { method: "POST", body: turn.audio }, "Transcribing and updating standup…", turn.timing, true);
    }
  } finally {
    draining = false;
    controls();
  }
}

function stopMic() {
  if (!microphone) return;
  const { stream, context, worklet, turns } = microphone;
  microphone = undefined;
  activeSpeaker = undefined;
  turns.reset();
  worklet.port.onmessage = null;
  worklet.disconnect();
  stream.getTracks().forEach(track => track.stop());
  context.close().catch(() => {});
  controls();
}

mic.addEventListener("click", async () => {
  if (useLive() || inCall()) {
    await liveMic();
    return;
  }
  if (microphone) { stopMic(); return; }
  if (joining || !room) return;
  if (spokenReplies && mode.value === "facilitator") void enablePlayback();
  joining = true;
  controls();
  let stream;
  let context;
  try {
    context = new AudioContext();
    const resumed = context.resume();
    // Attach a rejection handler while the browser is showing its microphone permission prompt.
    resumed.catch(() => {});
    stream = await navigator.mediaDevices.getUserMedia({
      audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true },
    });
    await resumed;
    await context.audioWorklet.addModule("/assets/mic-processor.js");
    const worklet = new AudioWorkletNode(context, "sabha-mic");
    const source = context.createMediaStreamSource(stream);
    const captureNote = element("capture-note");
    let smartTurnAvailable = true;
    captureNote.textContent = "The mic detects the end of each turn automatically.";
    const turns = new SpeechTurns({
      onsetFrames: () => playback.playing ? 2 : 4,
      onStart() {
        speechOnset++;
        activeSpeaker = speaker.value;
        stopReply();
        controls();
      },
      async isComplete(frames, signal) {
        if (!smartTurnAvailable) return false;
        const result = await api("/api/voice/end-of-turn", {
          method: "POST", body: speechWav(frames, context.sampleRate), signal,
        });
        return result.complete;
      },
      onDetectionError(error) {
        smartTurnAvailable = error.status !== 503;
        captureNote.textContent = "Using a five-second pause when Smart Turn is unavailable.";
      },
      onTurn(frames, clock) {
        const eventId = crypto.randomUUID();
        const query = new URLSearchParams({ participant_id: activeSpeaker, event_id: eventId });
        const timing = voiceTiming ? { ...clock, eventId } : null;
        activeSpeaker = undefined;
        if (audioQueue.length >= 6) {
          reportVoiceTiming(timing, "queue_full");
          feedback.textContent = "Too many updates are queued. Wait for Sabha AI before speaking again.";
        } else {
          audioQueue.push({ path: `/api/rooms/${room.id}/audio?${query}`, audio: speechWav(frames, context.sampleRate), timing });
          void drainAudio();
        }
        controls();
      },
    });
    microphone = { stream, context, worklet, turns };
    worklet.port.onmessage = ({ data }) => {
      if (microphone?.worklet === worklet) turns.push(data);
    };
    worklet.addEventListener("processorerror", () => {
      if (microphone?.worklet !== worklet) return;
      stopMic();
      feedback.textContent = "Microphone processing stopped. Join with mic to try again.";
    });
    for (const track of stream.getAudioTracks()) {
      track.addEventListener("ended", () => {
        if (microphone?.worklet !== worklet) return;
        stopMic();
        feedback.textContent = "Microphone disconnected.";
      });
    }
    source.connect(worklet).connect(context.destination);
    leftRoom = false;
    feedback.textContent = "";
    if (!room.meeting && !room.standup?.active) await beginMeeting();
  } catch {
    if (microphone?.context === context) stopMic();
    else {
      stream?.getTracks().forEach(track => track.stop());
      context?.close().catch(() => {});
    }
    feedback.textContent = "Couldn’t start the microphone. Check browser permissions or type a message.";
  } finally {
    joining = false;
    controls();
  }
});

window.addEventListener("pagehide", () => { stopReply(); live?.stop(); stopMic(); clearTimeout(silenceTimer); clearTimeout(teammateTimer); });
window.setInterval(refreshFollowups, 2000);
document.addEventListener("visibilitychange", refreshFollowups);
element("new-room").addEventListener("click", () => createRoom());
liveSupport.then(on => {
  liveUi = on;
  if (on) enterLiveUi();
  if (demoRun) tour = initTour("room", { mount: document.querySelector(".top-actions"), live: on });
  return createRoom(true);
});
