import { meetingLibrary } from "./admin-meetings.js";
import { workspaceDashboard } from "./admin-dashboard.js";
import { workspaceQuestions } from "./admin-ask.js";
import { RUN_KEY, openStandupRoom } from "./fresh-run.mjs";
import { brandGlyph, brandKinds } from "./brand-glyph.js";
import { initTour } from "./tour.js";

const byId = id => document.getElementById(id);
const workspacePicker = byId("workspaces");
const connectorForm = byId("connector-form");
const defaultsForm = byId("defaults-form");
const ssoForm = byId("sso-form");
const status = byId("admin-status");
const menuToggle = byId("menu-toggle");
const loginForm = byId("login-form");
const accessCode = byId("access-code");
const signInError = byId("sign-in-error");
const demo = document.documentElement.dataset.demo === "true";
const navigation = [...document.querySelectorAll("[data-panel]")].filter(link => demo
  ? ["overview", "meetings", "integrations", "ask"].includes(link.dataset.panel) : link.dataset.panel !== "ask");
const requestedDemo = new URLSearchParams(location.search).get("run");
let demoId = requestedDemo;
const providerNames = new Map([["sarvam", "Sarvam"], ["openai", "OpenAI"], ["elevenlabs", "ElevenLabs"]]);
const connectorMarks = new Map([["jira", "J"], ["mcp", "M"], ["brave", "B"]]);
let workspaces = [];
let current = null;
let busy = false;
let noticeTimer;

function notify(message, error = false) {
  clearTimeout(noticeTimer);
  status.textContent = message;
  status.dataset.error = String(error);
  if (message && !error) noticeTimer = setTimeout(() => { status.textContent = ""; }, 4500);
}

async function request(path, method = "GET", body) {
  const prefix = demo ? `/api/demos/${encodeURIComponent(demoId)}/workspace` : "/api/admin";
  const response = await fetch(`${prefix}${path}`, {
    method, ...(body === undefined ? {} : {
      headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
    }),
  });
  if (response.ok) return response.status === 204 ? null : response.json();
  const { detail } = await response.json().catch(() => ({}));
  const error = new Error(typeof detail === "string" ? detail
    : response.status === 422 ? "Check the form values and try again."
    : "The workspace service is unavailable. Try again.");
  error.status = response.status;
  throw error;
}

function signedOut() {
  workspaces = [];
  current = null;
  delete document.body.dataset.adminPanel;
  byId("console").hidden = true;
  byId("workspace-nav").hidden = true;
  byId("sign-out").hidden = true;
  byId("toolbar-workspace").textContent = "";
  byId("toolbar-panel").hidden = true;
  byId("sign-in").hidden = false;
}

async function run(action, { initial = false } = {}) {
  if (busy) return;
  busy = true;
  workspacePicker.disabled = true;
  notify("");
  try {
    await action();
  } catch (error) {
    if (error.status === 401 || initial) signedOut();
    if (!(initial && error.status === 401)) notify(error.message, true);
  } finally {
    busy = false;
    workspacePicker.disabled = false;
  }
}

function workspacePath() {
  return demo ? "" : `/workspaces/${workspacePicker.value}`;
}

const roomURL = id => `/?${new URLSearchParams(demo ? { room: id, demoRun: demoId } : { room: id })}`;
const library = meetingLibrary({ request, workspacePath, run, notify, openMeetings, roomURL });
const dashboard = workspaceDashboard({ request, workspacePath, run, notify, openRecord: library.openRecord, demo });
const questions = demo ? workspaceQuestions({ demoId: () => demoId, openRecord: library.openRecord }) : null;
const demoRoomLink = document.querySelector(".demo-room-link");
let demoRoomId;
let openingRoom = false;
// A plain click on "Open demo room" begins a new standup. Opening the link another way, such as in a new tab,
// still goes to the current run's room.
demoRoomLink.addEventListener("click", event => {
  if (!demo || !demoRoomId || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
  event.preventDefault();
  if (openingRoom) return;
  openingRoom = true;
  const request = async (path, options) => {
    const response = await fetch(path, options);
    if (!response.ok) throw Object.assign(new Error("Couldn’t open a new demo room."), { status: response.status });
    return response.json();
  };
  const storage = { setItem: (key, value) => localStorage.setItem(key, value) };
  openStandupRoom({ run: demoId, roomId: demoRoomId, request, storage, navigate: url => location.assign(url) })
    .catch(() => location.assign(demoRoomLink.href))
    .finally(() => { openingRoom = false; });
});
if (demo) {
  byId("integrations-title").nextElementSibling.textContent = "Sabha AI can look up and create tickets in the integrations you leave on.";
  byId("connector-list").nextElementSibling.textContent = "Switch one off and Sabha AI loses its tools in the meeting room. Try it, then ask for a ticket.";
}

function revealConnector(connector) {
  connectorForm.reset();
  connectorForm.elements.name.readOnly = Boolean(connector);
  if (connector) {
    for (const key of ["name", "kind", "description", "version", "url"]) {
      connectorForm.elements[key].value = connector[key];
    }
    connectorForm.elements.tools.value = connector.allowed_tools.join(", ");
  }
  connectorForm.hidden = false;
  connectorForm.elements[connector ? "kind" : "name"].focus();
}

function renderConnectors() {
  const list = byId("connector-list");
  const rows = current.connectors.map(connector => {
    const row = document.createElement("li");
    row.className = "connector";
    const mark = document.createElement("span");
    mark.className = "connector-mark";
    mark.setAttribute("aria-hidden", "true");
    mark.dataset.kind = connector.kind;
    row.dataset.enabled = String(connector.enabled);
    if (brandKinds.has(connector.kind)) {
      mark.append(brandGlyph(connector.kind));
    } else {
      mark.textContent = connectorMarks.get(connector.kind) ?? connector.kind.charAt(0).toUpperCase();
    }
    const detail = document.createElement("div");
    const label = document.createElement("div");
    label.className = "connector-label";
    const title = document.createElement("h3");
    title.textContent = connector.name;
    const state = document.createElement("span");
    state.className = "state";
    state.textContent = connector.enabled ? "Enabled" : connector.operator_approved ? "Disabled" : "Draft";
    state.dataset.state = state.textContent.toLowerCase();
    const description = document.createElement("p");
    description.textContent = connector.description;
    const meta = document.createElement("p");
    meta.className = "connector-meta";
    meta.textContent = `${connector.kind} · v${connector.version} · ${new URL(connector.url).host}`;
    label.append(title, state);
    detail.append(label, description, meta);
    const action = document.createElement("button");
    action.type = "button";
    action.textContent = connector.operator_approved ? connector.enabled ? "Disable" : "Enable" : "Edit draft";
    action.dataset.connector = connector.name;
    action.setAttribute("aria-label", `${action.textContent} ${connector.name}`);
    action.addEventListener("click", () => {
      if (!connector.operator_approved) {
        revealConnector(connector);
        return;
      }
      void run(async () => {
        await request(`${workspacePath()}/connectors/${encodeURIComponent(connector.name)}/enabled`, "PUT",
          { enabled: !connector.enabled });
        await loadWorkspace();
        notify(connector.enabled ? "Connector disabled." : "Connector enabled.");
        list.querySelector(`[data-connector="${CSS.escape(connector.name)}"]`)?.focus();
      });
    });
    row.append(mark, detail, action);
    return row;
  });
  if (!rows.length) {
    const empty = document.createElement("li");
    empty.className = "empty-connectors";
    empty.textContent = "No connectors registered. Add a connector to get started.";
    rows.push(empty);
  }
  list.replaceChildren(...rows);
}

function renderOverview() {
  const workspace = workspaces.find(item => item.id === workspacePicker.value);
  const name = workspace.name || "Workspace";
  const role = workspace.role;
  const settings = current.settings;
  byId("workspace-initial").textContent = Array.from(name.trim())[0]?.toLocaleUpperCase() ?? "S";
  byId("workspace-role").textContent = role;
  byId("toolbar-workspace").textContent = name;
  byId("overview-workspace").textContent = name;
  byId("ask-workspace-name").textContent = name;
  const enabled = current.connectors.filter(connector => connector.enabled).length;
  const drafts = current.connectors.filter(connector => !connector.operator_approved).length;
  byId("connector-summary").textContent = demo ? `${enabled} of ${current.connectors.length} on`
    : `${enabled} enabled · ${drafts} ${drafts === 1 ? "draft" : "drafts"}`;
  byId("entra-summary").textContent = settings.entra_tenant_id ? "Entra draft saved" : "Access code";
  byId("overview-agent").textContent = providerNames.get(settings.agent_provider);
  byId("overview-transcription").textContent = providerNames.get(settings.transcription_provider);
  byId("overview-voice").textContent = providerNames.get(settings.speech_provider);
  byId("overview-mode").textContent = settings.meeting_mode === "transcribe" ? "Transcribe" : "Facilitator";
}

function setMenu(open) {
  document.body.dataset.menu = open ? "open" : "closed";
  menuToggle.setAttribute("aria-expanded", String(open));
}

function showPanel({ focus = false } = {}) {
  const selected = navigation.find(item => item.hash === location.hash) ?? navigation[0];
  document.body.dataset.adminPanel = selected.dataset.panel;
  if (selected.dataset.panel !== "ask") questions?.stop();
  const dashboardHeading = selected.dataset.panel === "overview" ? dashboard.showView(location.hash) : null;
  for (const item of navigation) {
    byId(item.dataset.panel).hidden = item !== selected;
    if (item === selected) item.setAttribute("aria-current", "page");
    else item.removeAttribute("aria-current");
  }
  byId("toolbar-panel").textContent = selected.textContent.trim();
  if (focus && !byId("console").hidden) {
    setMenu(false);
    window.scrollTo(0, 0);
    (dashboardHeading ?? byId(selected.dataset.panel).querySelector("h1")).focus({ preventScroll: true });
  }
}

function openMeetings() {
  if (location.hash === "#meetings") return;
  history.pushState(null, "", "#meetings");
  showPanel({ focus: true });
}

async function loadWorkspace() {
  connectorForm.hidden = true;
  if (demo) {
    const [connectors] = await Promise.all([request("/connectors"), library.loadMeetings(), dashboard.load(),
      dashboard.loadTickets(), dashboard.loadPeople()]);
    current.connectors = connectors;
    renderConnectors();
    renderOverview();
    return;
  }
  const [overview] = await Promise.all([request(workspacePath()), library.loadWorkspace(), dashboard.load()]);
  current = overview;
  for (const key of ["agent_provider", "transcription_provider", "speech_provider", "meeting_mode"]) {
    defaultsForm.elements[key].value = current.settings[key];
  }
  ssoForm.elements.entra_tenant_id.value = current.settings.entra_tenant_id ?? "";
  renderConnectors();
  renderOverview();
  dashboard.setTicketConnectors(current.connectors);
}

async function loadSession() {
  if (demo) {
    if (new URLSearchParams(location.search).has("ticket") && ["", "#overview"].includes(location.hash)) {
      history.replaceState(null, "", "#tickets");
    }
    let workspace;
    if (!demoId) {
      try { demoId = localStorage.getItem(RUN_KEY); } catch { /* Storage may be restricted. */ }
      if (demoId) {
        try { workspace = await request(""); }
        catch (error) {
          if (error.status !== 404 && error.status !== 422) throw error;
          demoId = null;
        }
      }
    }
    if (!demoId) {
      const response = await fetch("/api/demos", { method: "POST" });
      if (!response.ok) throw new Error("Couldn’t start this demo workspace. Reload to try again.");
      demoId = (await response.json()).id;
    }
    workspace ??= await request("");
    const url = new URL(location.href);
    url.searchParams.set("run", demoId);
    history.replaceState(null, "", url);
    try {
      if (!requestedDemo || !localStorage.getItem(RUN_KEY)) localStorage.setItem(RUN_KEY, demoId);
    } catch { /* Storage may be restricted. */ }
    workspaces = [workspace];
    workspacePicker.replaceChildren(new Option(workspace.name, workspace.id));
    current = { settings: workspace.settings, connectors: [] };
    renderOverview();
    demoRoomId = workspace.room_id;
    demoRoomLink.href = roomURL(workspace.room_id);
    await loadWorkspace();
    byId("workspace-nav").hidden = false;
    byId("toolbar-panel").hidden = false;
    byId("sign-in").hidden = true;
    byId("console").hidden = false;
    showPanel();
    await questions.loadHistory();
    initTour("admin", { mount: document.querySelector(".toolbar-actions"), auto: true });
    void questions.checkAvailability();
    return;
  }
  workspaces = await request("/workspaces");
  workspacePicker.replaceChildren(...workspaces.map(item => new Option(item.name, item.id)));
  const remembered = sessionStorage.getItem("sabhaAdminWorkspace");
  if (workspaces.some(item => item.id === remembered)) workspacePicker.value = remembered;
  await loadWorkspace();
  byId("workspace-nav").hidden = false;
  byId("sign-out").hidden = false;
  byId("toolbar-panel").hidden = false;
  byId("sign-in").hidden = true;
  byId("console").hidden = false;
  showPanel();
}

loginForm.addEventListener("submit", event => {
  event.preventDefault();
  void run(async () => {
    const button = loginForm.querySelector('button[type="submit"]');
    const label = byId("sign-in-label");
    const token = accessCode.value.trim();
    clearSignInError();
    accessCode.value = "";
    button.disabled = true;
    label.textContent = "Signing in…";
    try {
      await request("/session", "POST", { token });
    } catch (error) {
      if (error.status !== 401) throw error;
      signInError.textContent = error.message;
      accessCode.setAttribute("aria-invalid", "true");
      accessCode.setAttribute("aria-describedby", signInError.id);
      accessCode.focus();
      return;
    } finally {
      button.disabled = false;
      label.textContent = "Sign in";
    }
    await loadSession();
    showPanel({ focus: true });
  });
});

function clearSignInError() {
  signInError.textContent = "";
  accessCode.removeAttribute("aria-invalid");
  accessCode.removeAttribute("aria-describedby");
}

accessCode.addEventListener("input", clearSignInError);

byId("refresh-dashboard").addEventListener("click", () => void run(async () => {
  await Promise.all([dashboard.load(), library.loadMeetings()]);
  void dashboard.loadTickets();
}));

byId("sign-out").addEventListener("click", () => void run(async () => {
  await request("/session", "DELETE");
  signedOut();
  setMenu(false);
  byId("access-code").focus();
}));

workspacePicker.addEventListener("change", () => void run(async () => {
  // Avoid showing details from the previously selected workspace on a failed fetch.
  byId("console").hidden = true;
  await loadWorkspace();
  sessionStorage.setItem("sabhaAdminWorkspace", workspacePicker.value);
  byId("console").hidden = false;
}));

menuToggle.addEventListener("click", () => {
  const open = menuToggle.getAttribute("aria-expanded") !== "true";
  setMenu(open);
  if (open) byId("workspace-sidebar").querySelector(".brand").focus();
});
document.addEventListener("pointerdown", event => {
  if (menuToggle.getAttribute("aria-expanded") === "true"
      && !menuToggle.contains(event.target) && !byId("workspace-sidebar").contains(event.target)) setMenu(false);
});
const railControls = document.querySelectorAll(".rail-toggle, .workspace-switch, .navigation a");
for (const control of railControls) {
  control.addEventListener("pointerleave", () => delete control.dataset.tipDismissed);
  control.addEventListener("focusout", event => {
    if (!control.contains(event.relatedTarget)) delete control.dataset.tipDismissed;
  });
}
document.addEventListener("keydown", event => {
  if (event.key !== "Escape") return;
  if (menuToggle.getAttribute("aria-expanded") === "true") {
    setMenu(false);
    menuToggle.focus();
  }
  for (const control of railControls) {
    if (control.matches(":hover, :focus-within")) control.dataset.tipDismissed = "true";
  }
});
document.querySelector(".skip-link").addEventListener("click", event => {
  event.preventDefault();
  setMenu(false);
  byId("main-content").focus();
});
window.addEventListener("hashchange", () => showPanel({ focus: true }));
window.addEventListener("pageshow", event => {
  if (event.persisted && current) void run(loadWorkspace);
});
for (const link of navigation) {
  link.addEventListener("click", event => {
    if (location.hash !== link.hash) return;
    event.preventDefault();
    showPanel({ focus: true });
  });
}

byId("new-connector").addEventListener("click", () => revealConnector());
byId("cancel-connector").addEventListener("click", () => { connectorForm.hidden = true; byId("new-connector").focus(); });
connectorForm.addEventListener("submit", event => {
  event.preventDefault();
  void run(async () => {
    const { tools, ...fields } = Object.fromEntries(new FormData(connectorForm));
    const allowed_tools = tools.split(",").map(tool => tool.trim()).filter(Boolean);
    await request(`${workspacePath()}/connector-drafts`, "PUT", { ...fields, allowed_tools });
    await loadWorkspace();
    notify("Connector draft saved.");
    byId("new-connector").focus();
  });
});

for (const [form, path, message] of [
  [defaultsForm, "defaults", "Meeting defaults saved."], [ssoForm, "entra-draft", "SSO draft saved."],
]) {
  form.addEventListener("submit", event => {
    event.preventDefault();
    void run(async () => {
      const changes = Object.fromEntries(new FormData(form));
      if (changes.entra_tenant_id === "") changes.entra_tenant_id = null;
      await request(`${workspacePath()}/${path}`, "PUT", changes);
      Object.assign(current.settings, changes);
      renderOverview();
      notify(message);
    });
  });
}

void run(loadSession, { initial: true });
