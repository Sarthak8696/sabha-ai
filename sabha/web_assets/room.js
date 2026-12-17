import { SILENCE_MS, SpeechTurns, speechWav } from "./turn-detection.mjs";
import { ReplyPlayback } from "./reply-playback.mjs";
import { LIVE_REPLY_TYPE, voiceEvents } from "./live-voice.mjs";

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
const panelTabs = [element("transcript-tab"), element("notes-tab"), followupTab, element("people-tab")];
const parameters = new URLSearchParams(location.search);
const voiceTiming = parameters.get("voiceTiming") === "1";
const workspaceRoom = parameters.get("room");
const demoRun = parameters.get("demoRun");
if (workspaceRoom) {
  element("new-room").hidden = true;
  element("admin-link").href = demoRun ? `/admin?${new URLSearchParams({ run: demoRun })}#meetings` : "/admin#meetings";
  element("admin-link-label").textContent = "Meeting library";
}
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
let spokenReplies = sessionStorage.getItem("sabhaSpokenReplies") !== "off";
let attendance = new Set();
let silenceTimer;
let speechOnset = 0;
let liveReply;
const playback = new ReplyPlayback(controls);

const lastReply = state => state?.messages.findLast(entry => entry.source === "agent");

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

function controls() {
  const sending = busy || draining || audioQueue.length > 0;
  const transcribing = room?.meeting?.mode === "transcribe";
  const joined = !leftRoom && Boolean(microphone || room?.meeting || room?.standup?.active);
  element("send").disabled = sending || !room || leftRoom || Boolean(activeSpeaker);
  message.disabled = !room || leftRoom;
  element("new-room").disabled = sending || joining || Boolean(activeSpeaker);
  speaker.disabled = joining || !room || leftRoom || Boolean(activeSpeaker);
  mic.disabled = joining || !room || !navigator.mediaDevices?.getUserMedia || !window.AudioWorkletNode
    || (!room.meeting && !microphone && attendance.size === 0);
  element("mic-label").textContent = microphone ? "Mute mic" : joined ? "Unmute mic" : "Join with mic";
  mic.setAttribute("aria-pressed", String(Boolean(microphone)));
  element("mic-state").textContent = playback.playing ? "Sabha AI speaking" : activeSpeaker ? "Hearing you"
    : playback.active ? "Preparing speech" : microphone ? "Listening" : "Mic off";
  element("mic-state").dataset.live = String(Boolean(microphone));
  element("room-status").textContent = leftRoom ? "You left the meeting" : joined ? "In meeting" : "Ready to join";
  element("room-status").dataset.live = String(joined);
  leaveRoom.disabled = !joined || joining;
  mode.disabled = sending || joining || !room || Boolean(room.meeting) || Boolean(room.standup?.active);
  startMeeting.disabled = leftRoom ? sending || joining : mode.disabled || attendance.size === 0;
  startMeeting.hidden = Boolean(room?.meeting) && !leftRoom;
  element("start-meeting-label").textContent = leftRoom ? "Rejoin in chat" : "Start in chat";
  spoken.disabled = transcribing || leftRoom;
  element("spoken-label").textContent = spokenReplies && !transcribing ? "Spoken replies on" : "Spoken replies off";
  spoken.setAttribute("aria-pressed", String(spokenReplies && !transcribing));
  play.disabled = transcribing || leftRoom || (!playback.active && !lastReply(room));
  element("play-label").textContent = playback.active ? "Stop reply" : "Play last reply";
  element("play-symbol").setAttribute("href", playback.active ? "/assets/icons.svg#stop" : "/assets/icons.svg#play");
  for (const tile of element("participants").children) {
    tile.dataset.speaking = String(tile.dataset.agent === "true" ? playback.playing : tile.dataset.participant === activeSpeaker);
  }
  scheduleSilence();
}

function scheduleSilence() {
  clearTimeout(silenceTimer);
  if (room?.meeting?.mode !== "facilitator" || !room.standup?.active || room.standup.waiting || room.standup.held_for_update
      || leftRoom || !microphone || joining || busy || draining || audioQueue.length || activeSpeaker
      || playback.active || (spokenReplies && speechStatus.textContent)) return;
  const position = room.messages.at(-1)?.position ?? 0;
  silenceTimer = setTimeout(() => {
    void submit(`/api/rooms/${room.id}/silence`, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ after_position: position }),
    }, "Checking who’s up next…");
  }, SILENCE_MS);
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
  if (spokenReplies && mode.value === "facilitator") void enablePlayback();
  void beginMeeting();
});

leaveRoom.addEventListener("click", () => {
  leftRoom = true;
  audioQueue.length = 0;
  stopMic();
  stopReply();
  feedback.textContent = "";
  speechStatus.textContent = "";
  startMeeting.focus();
});

panelToggle.addEventListener("click", () => {
  meetingPanel.hidden = !meetingPanel.hidden;
  panelToggle.setAttribute("aria-expanded", String(!meetingPanel.hidden));
});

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
    return;
  }
  speechStatus.textContent = "";
  try {
    const played = await playback.play(scopedURL(`/api/rooms/${room.id}/messages/${entry.id}/speech`), timing,
      () => reportVoiceTiming(timing, "playback_started"));
    if (!played && !timing?.audioStarted) reportVoiceTiming(timing, "playback_cancelled");
  } catch (error) {
    reportVoiceTiming(timing, "playback_failed");
    speechStatus.textContent = error.message;
    controls();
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
    if (await enablePlayback() && spokenReplies) void playReply(lastReply(room));
  } else stopReply();
});

play.addEventListener("click", async () => {
  if (playback.active) stopReply();
  else if (await enablePlayback()) void playReply(lastReply(room));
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
    name.textContent = person.name;
    const state = document.createElement("span");
    state.className = "tile-state";
    const caption = document.createElement("div");
    caption.className = "tile-caption";
    caption.append(name);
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
    ...room.participants.map(person => `${person.name} · ${attendance.has(person.id) ? "Present" : "Absent"}`),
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
  const speakers = room.meeting ? room.participants.filter(person => attendance.has(person.id)) : room.participants;
  speaker.replaceChildren(...speakers.map(person => new Option(person.name, person.id)));
  if (speakers.some(person => person.id === previous)) speaker.value = previous;
  transcript.replaceChildren(...room.messages.map(entry => {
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
    meta.append(name, source);
    const body = document.createElement("p");
    body.className = "message-body";
    body.textContent = entry.body;
    row.append(meta, body);
    return row;
  }));
  element("empty").hidden = room.messages.length !== 0;
  transcript.scrollTop = transcript.scrollHeight;
  const standup = room.standup;
  const stageStatus = room.meeting?.mode === "transcribe" ? "Transcribing only"
    : standup?.waiting ? `Still waiting for ${standup.remaining.join(", ")}`
    : standup?.active ? `Up next · ${standup.remaining[0]}`
    : standup?.remaining.length ? `Ended · Missing ${standup.remaining.join(", ")}`
    : standup ? "Standup complete" : "Waiting to start";
  element("standup-state").textContent = stageStatus;
  element("stage-caption").textContent = stageStatus;
  renderParticipants();
  renderPeopleCount();
  renderNotes();
  renderFollowups();
  controls();
}

async function createRoom(restore = false) {
  stopReply();
  speechStatus.textContent = "";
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
    const previousReply = lastReply(room)?.id;
    const previousOnset = speechOnset;
    if (timing) timing.submitted = performance.now();
    const { snapshot, streamed } = canStream && spokenReplies && room.meeting?.mode !== "transcribe"
      ? await requestSpokenTurn(path, options, timing)
      : { snapshot: await api(path, options, timing), streamed: false };
    render(snapshot);
    if (timing) timing.replyReady = performance.now();
    feedback.textContent = "";
    const reply = lastReply(room);
    if (reply && reply.id !== previousReply) {
      if (!spokenReplies) reportVoiceTiming(timing, "chat_only");
      else if (speechOnset !== previousOnset) reportVoiceTiming(timing, "playback_superseded");
      else if (!streamed) void playReply(reply, timing);
    } else reportVoiceTiming(timing, "no_reply");
    return true;
  } catch (error) {
    reportVoiceTiming(timing, "turn_failed");
    feedback.textContent = error.message;
    return false;
  } finally {
    busy = false;
    controls();
    if (!draining) void drainAudio();
  }
}

element("composer").addEventListener("submit", async event => {
  event.preventDefault();
  const text = message.value.trim();
  if (!text || !room || leftRoom || busy || draining || activeSpeaker) return;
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

window.addEventListener("pagehide", () => { stopReply(); stopMic(); clearTimeout(silenceTimer); });
window.setInterval(refreshFollowups, 2000);
document.addEventListener("visibilitychange", refreshFollowups);
element("new-room").addEventListener("click", () => createRoom());
createRoom(true);
