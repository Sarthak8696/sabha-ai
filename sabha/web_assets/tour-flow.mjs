// The guided tour as plain data and pure functions. tour.js draws it; nothing here touches the page.

export const STORAGE_KEY = "sabhaTour";
export const EXAMPLE_REQUEST = "Sabha, create a ticket for the flaky checkout test and assign it to Lee.";

// A step with `advanceOn` waits for the visitor to do something and finishes by itself when they have.
// `hint` says what to do. Steps without `advanceOn` end with the Next button.
// `live` is what the step says instead when the room is a live voice call: the mic and the Chat button take the
// place of the typed controls, and Chat is a slide-over that is closed, so a step never points into it.
export const STEPS = [
  { id: "welcome", page: "admin", target: null, title: "Welcome to Sabha AI",
    body: "Sabha AI is a meeting assistant. In this demo she runs a standup with four simulated teammates, keeps notes and creates tickets in the demo workspace. The tour takes about three minutes. Close it any time and restart it with the Tour button.",
    nextLabel: "Start the tour" },
  { id: "blockers", page: "admin", target: ".attention-card", side: "bottom", title: "What the team is stuck on",
    body: "These blockers were captured in earlier meetings. Each one waits on something else, so resolving one unblocks the work that depends on it." },
  { id: "integrations", page: "admin", target: "a[data-panel=\"integrations\"]", side: "right", title: "Give Sabha AI tools",
    body: "Integrations are the tools Sabha AI can use during a meeting.", advanceOn: "panel:integrations", hint: "Select Integrations.",
    fallback: { target: "#menu-toggle", hint: "Open the menu, then select Integrations." } },
  { id: "connectors", page: "admin", target: "#connector-list", side: "top", title: "Demo tracker integrations",
    body: "These simulated Jira and GitLab connectors save tickets in the demo workspace. Switch one off and Sabha AI loses that tool in the meeting. Leave both on for now." },
  { id: "ask-open", page: "admin", target: "a[data-panel=\"ask\"]", side: "right", title: "Ask about the workspace",
    body: "You can also ask Sabha AI questions about this workspace.", advanceOn: "panel:ask", hint: "Select Ask Sabha AI.",
    fallback: { target: "#menu-toggle", hint: "Open the menu, then select Ask Sabha AI." } },
  { id: "ask-question", page: "admin", target: ".ask-call-controls", side: "top", title: "Talk to Sabha",
    body: "Tap the mic and ask, for example “What is blocking the Checkout rollout?”. She answers from this workspace’s records. Open the Transcript to read it back or to type instead.",
    advanceOn: "ask-answered", hint: "Ask a question." },
  { id: "open-room", page: "admin", target: ".demo-room-link", side: "bottom", goto: "#overview", title: "Join the meeting",
    body: "Now the main event: a live standup with Sabha AI.", hint: "Select Open demo room." },
  { id: "join", page: "room", target: "#join-form", side: "bottom", title: "Pick a name",
    body: "You join as a person, next to four simulated teammates. Sabha AI treats you like anyone else in the room.",
    advanceOn: "joined", hint: "Enter a name and select Join meeting." },
  { id: "start-meeting", page: "room", target: "#start-meeting", side: "bottom", title: "Start the meeting",
    body: "Leave the mode on Facilitator. Sabha AI opens the meeting and asks each person for an update in turn.",
    advanceOn: "meeting-started", hint: "Select Start in chat.",
    live: { target: "#mic", side: "top", title: "Join the call",
      body: "Leave the mode on Facilitator and tap the mic. Sabha AI speaks to you live: she opens the meeting and asks each person for an update in turn.",
      hint: "Select Join with mic and allow the microphone." } },
  { id: "your-update", page: "room", target: "#composer", side: "top", title: "Give your update",
    body: "Watch Sabha AI go round the room. When she asks you, say what you did and anything that blocks you.",
    advanceOn: "message-sent", hint: "Type an update and select Send.",
    live: { target: ".call-bar", title: "Give your update",
      body: "Sabha AI goes round the room and the teammates’ replies appear as captions on the stage. When she asks you, just say what you did and anything that blocks you.",
      hint: "Say an update. Chat has a box if you would rather type." } },
  { id: "create-ticket", page: "room", target: "#composer", side: "top", title: "Ask her to do something",
    body: "Ask Sabha AI to create a demo ticket. She picks the Jira or GitLab demo tool and posts the result in the chat.",
    advanceOn: "action", hint: "Send a request to create a ticket.", example: EXAMPLE_REQUEST,
    live: { target: ".call-bar", example: undefined, title: "Ask her to do something",
      body: `Ask Sabha AI to create a demo ticket, out loud. For example: “${EXAMPLE_REQUEST}” She picks the Jira or GitLab demo tool.`,
      hint: "Say a request to create a ticket." } },
  { id: "ticket-card", page: "room", target: "#transcript .action-card", side: "left", title: "That is a real tool call",
    body: "The key, project, assignee and status come from the demo workspace. Select the key to open it there.",
    live: { target: "#panel-toggle", side: "top",
      body: "She called the demo tracker. Open Chat to find the ticket card: the key, project, assignee and status come from the demo workspace, and the key opens it there." } },
  { id: "tickets-board", page: "room", target: "#admin-link", side: "bottom", title: "See it in the workspace",
    body: "The ticket was written to the workspace’s own store. Go back to see it there.", hint: "Select Meeting library." },
  { id: "done", page: "admin", target: "#recent-ticket-list > li:first-child", side: "bottom", goto: "#tickets", title: "Your ticket is on the board",
    body: "That is the whole loop: a request in the meeting, a tool call, a record in the workspace. Next, switch Jira off under Integrations and ask for another ticket to see what she does.",
    nextLabel: "Finish" },
];

/** The step as this visitor meets it: in a live call a step may say something else. */
export const forCall = (step, live) => (live && step?.live ? { ...step, ...step.live } : step);

const indexOf = id => STEPS.findIndex(step => step.id === id);
const active = state => state?.status === "active";

export const startOn = page => ({ status: "active", step: STEPS.find(step => step.page === page).id });

export function currentStep(state, page) {
  const step = active(state) ? STEPS[indexOf(state.step)] : null;
  return step?.page === page ? step : null;
}

export function advance(state) {
  if (!active(state)) return state;
  const next = STEPS[indexOf(state.step) + 1];
  return next ? { status: "active", step: next.id } : { status: "complete", step: state.step };
}

export const dismiss = state => (active(state) ? { ...state, status: "dismissed" } : state);

/** Finish every step whose advance signal is in `names`, one after another. */
export function onSignals(state, names) {
  let next = state;
  while (active(next)) {
    const step = STEPS[indexOf(next.step)];
    if (!step.advanceOn || !names.includes(step.advanceOn)) break;
    next = advance(next);
  }
  return next;
}

/** Arriving on the page the following step belongs to continues the tour; anywhere else it stays paused. */
export function onPage(state, page) {
  if (!active(state)) return state;
  const index = indexOf(state.step);
  if (STEPS[index].page === page || STEPS[index + 1]?.page !== page) return state;
  return advance(state);
}

export const position = state => ({ number: indexOf(state.step) + 1, total: STEPS.length });

/** What the visitor has already done, read from the page's own state. */
export function signalsFor(page, context) {
  if (page === "admin") {
    const panel = context.hash?.slice(1);
    return [...(["integrations", "ask"].includes(panel) ? [`panel:${panel}`] : []), ...(context.askAnswered ? ["ask-answered"] : [])];
  }
  const { room, visitor } = context;
  if (!visitor) return [];
  return [
    "joined",
    ...(room?.meeting ? ["meeting-started"] : []),
    ...(room?.messages?.some(entry => entry.participant_id === visitor) ? ["message-sent"] : []),
    ...(room?.actions?.some(action => action.payload?.key) ? ["action"] : []),
  ];
}
