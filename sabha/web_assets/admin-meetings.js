const element = id => document.getElementById(id);
const meetingList = element("meeting-list");
const recentMeetings = element("recent-meeting-list");
const inviteList = element("invite-list");
const meetingForm = element("meeting-form");
const inviteForm = element("invite-form");
const record = element("meeting-record");
const todayFormat = new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "short" });
const timeFormat = new Intl.DateTimeFormat(undefined, { timeStyle: "short" });
const roomUrl = id => "/?room=" + encodeURIComponent(id);

function node(tag, text, className) {
  const result = document.createElement(tag);
  if (text) result.textContent = text;
  if (className) result.className = className;
  return result;
}

function action(label, handler) {
  const button = node("button", label);
  button.type = "button";
  button.addEventListener("click", handler);
  return button;
}

function row(symbol, title, detail, actions) {
  const item = node("li", "", "connector");
  const badge = node("span", "", "library-symbol");
  const namespace = "http://www.w3.org/2000/svg";
  const icon = document.createElementNS(namespace, "svg");
  const use = document.createElementNS(namespace, "use");
  icon.setAttribute("class", "ui-icon");
  icon.setAttribute("aria-hidden", "true");
  icon.setAttribute("focusable", "false");
  use.setAttribute("href", "/assets/icons.svg#" + symbol);
  icon.append(use);
  badge.append(icon);
  const info = node("div");
  info.append(node("h3", title), node("p", detail, "connector-meta"));
  item.append(badge, info, actions);
  return item;
}

function fillList(list, rows, emptyText) {
  list.replaceChildren(...(rows.length ? rows : [node("li", emptyText, "empty-connectors")]));
}

function setForm(form, opener, cancel) {
  element(opener).addEventListener("click", () => {
    form.hidden = false;
    form.elements.title.focus();
  });
  element(cancel).addEventListener("click", () => {
    form.hidden = true;
    form.reset();
    element(opener).focus();
  });
}

function renderRecord(meeting, eventId, roomURL, openSource) {
  const mode = meeting.meeting?.mode === "facilitator" ? "Facilitator" : "Transcribe";
  element("record-title").textContent = meeting.title;
  element("record-meta").textContent = [todayFormat.format(new Date(meeting.created_at)),
    meeting.meeting ? mode : "Room ready"].join(" · ");
  element("record-room").href = roomURL(meeting.id);
  const transcript = element("record-transcript");
  const notes = element("record-notes");
  const sourceEntries = new Map();
  const entries = meeting.messages.map(message => {
    const item = node("li");
    item.tabIndex = -1;
    const timestamp = node("time", timeFormat.format(new Date(message.created_at)));
    timestamp.dateTime = message.created_at;
    item.append(node("strong", message.speaker), timestamp, node("p", message.body));
    sourceEntries.set(message.id, item);
    return item;
  });
  const noteRows = meeting.notes.map(note => {
    const item = node("li");
    item.append(node("strong", note.kind === "blocker" ? "Blocker" : "Note"), node("p", note.body));
    const source = sourceEntries.get(note.event_id);
    if (source) item.append(action("View source", () => source.focus()));
    return item;
  });
  for (const update of meeting.followups ?? []) {
    const item = node("li");
    item.append(node("strong", "Sabha AI follow-up"), node("p", update.body));
    const source = sourceEntries.get(update.event_id);
    if (source) item.append(action("View blocker excerpt", () => source.focus()));
    for (const dependency of update.dependencies ?? []) {
      const date = node("time", todayFormat.format(new Date(dependency.resolved_at)));
      date.dateTime = dependency.resolved_at;
      const detail = node("p");
      detail.append(`${dependency.body} · Marked resolved `, date);
      const open = action(`View ${dependency.body} excerpt`, () => {
        const local = sourceEntries.get(dependency.event_id);
        if (local) local.focus();
        else openSource(dependency.room_id, dependency.event_id);
      });
      item.append(detail, open);
    }
    noteRows.push(item);
  }
  for (const update of meeting.standup?.updates ?? []) {
    if (!update.blocker || update.blocker_event_id) continue;
    const item = node("li");
    item.append(node("strong", update.speaker + " · Blocker"), node("p", update.blocker));
    noteRows.push(item);
  }
  fillList(transcript, entries, "No transcript saved yet.");
  fillList(notes, noteRows, "No notes or blockers saved.");
  meetingList.hidden = true;
  meetingForm.hidden = true;
  record.hidden = false;
  (sourceEntries.get(eventId) ?? element("record-title")).focus();
}

export function meetingLibrary({ request, workspacePath, run, notify, openMeetings, roomURL = roomUrl }) {
  function showList() {
    record.hidden = true;
    meetingList.hidden = false;
  }

  async function openRecord(roomId, eventId) {
    const details = await request(workspacePath() + "/meetings/" + encodeURIComponent(roomId));
    openMeetings();
    renderRecord(details, eventId, roomURL, (id, source) => void run(() => openRecord(id, source)));
  }

  function loadMeetings() {
    return request(workspacePath() + "/meetings").then(meetings => {
      function meetingRow(meeting) {
        const label = meeting.mode === "facilitator" ? "Facilitator" : meeting.mode === "transcribe" ? "Transcribe" : "Room ready";
        const turns = `${meeting.turns} transcript ${meeting.turns === 1 ? "entry" : "entries"}`;
        const detail = [todayFormat.format(new Date(meeting.created_at)), label, turns].join(" · ");
        const open = action("View record", () => void run(() => openRecord(meeting.id)));
        open.setAttribute("aria-label", "View record for " + meeting.title);
        return row("transcript", meeting.title, detail, open);
      }
      fillList(meetingList, meetings.map(meetingRow), "Start a browser room to record the first meeting for this workspace.");
      fillList(recentMeetings, meetings.slice(0, 3).map(meetingRow), "No meeting records yet. Start a browser room from the meeting library.");
    });
  }

  function loadInvites() {
    return request(workspacePath() + "/teams-invites").then(invites => {
      const rows = invites.map(invite => {
        const open = node("a", "Open in Teams", "button quiet");
        open.href = invite.join_url;
        open.target = "_blank";
        open.rel = "noopener noreferrer";
        open.setAttribute("aria-label", "Open in Teams: " + invite.title);
        const remove = action("Remove", () => void run(async () => {
          await request(workspacePath() + "/teams-invites/" + encodeURIComponent(invite.id), "DELETE");
          await loadInvites();
          notify("Invitation removed.");
          element("new-invite").focus();
        }));
        remove.setAttribute("aria-label", "Remove invitation for " + invite.title);
        const actions = node("div", "", "form-actions");
        actions.append(open, remove);
        return row("calendar", invite.title, todayFormat.format(new Date(invite.starts_at)), actions);
      });
      fillList(inviteList, rows, "No Teams invitations saved.");
    });
  }

  setForm(meetingForm, "new-meeting", "cancel-meeting");
  setForm(inviteForm, "new-invite", "cancel-invite");
  element("new-meeting").addEventListener("click", showList);
  element("close-record").addEventListener("click", () => {
    showList();
    element("meetings-title").focus();
  });
  element("refresh-meetings").addEventListener("click", () => void run(async () => {
    await loadMeetings();
    showList();
    notify("Meeting library refreshed.");
  }));
  meetingForm.addEventListener("submit", event => {
    event.preventDefault();
    void run(async () => {
      const { id } = await request(workspacePath() + "/meetings", "POST", { title: meetingForm.elements.title.value });
      location.assign(roomURL(id));
    });
  });
  inviteForm.addEventListener("submit", event => {
    event.preventDefault();
    void run(async () => {
      const invite = Object.fromEntries(new FormData(inviteForm));
      invite.starts_at = new Date(invite.starts_at).toISOString();
      await request(workspacePath() + "/teams-invites", "POST", invite);
      await loadInvites();
      inviteForm.reset();
      inviteForm.hidden = true;
      notify("Teams invitation saved.");
      element("new-invite").focus();
    });
  });

  return {
    openRecord,
    loadMeetings,
    async loadWorkspace() {
      showList();
      for (const form of [meetingForm, inviteForm]) {
        form.reset();
        form.hidden = true;
      }
      await Promise.all([loadMeetings(), loadInvites()]);
    },
  };
}
