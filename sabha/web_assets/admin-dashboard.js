const byId = id => document.getElementById(id);
const dateFormat = new Intl.DateTimeFormat(undefined, { dateStyle: "medium" });

function node(tag, text, className) {
  const element = document.createElement(tag);
  if (text) element.textContent = text;
  if (className) element.className = className;
  return element;
}

function button(text, handler, className) {
  const element = node("button", text, className);
  element.type = "button";
  element.addEventListener("click", handler);
  return element;
}

export function workspaceDashboard({ request, workspacePath, run, notify, openRecord, demo = false }) {
  const dependencyForm = byId("dependency-form");
  const blocker = dependencyForm.elements.blocker;
  const prerequisite = dependencyForm.elements.prerequisite;
  const ticketConnector = byId("ticket-connector");
  let openBlockers = [];
  let ticketRequest = 0;

  function source(item, label = "View source") {
    const open = button(label, () => void run(() => openRecord(item.room_id, item.event_id)), "text-action");
    if (label !== item.body) open.setAttribute("aria-label", `${label}: ${item.body.slice(0, 120)}`);
    return open;
  }

  function itemRow(item, label, marked, heading) {
    const row = node("li", null, "dashboard-entry");
    const copy = node("div", null, "dashboard-entry-copy");
    copy.append(node("p", item.body, "item-body"),
      node("p", `${item.meeting} · ${item.speaker} · ${dateFormat.format(new Date(item.created_at))}`, "panel-note"));
    const actions = node("div", null, "dashboard-entry-actions");
    const mark = button(label, () => void run(async () => {
      await request(`${workspacePath()}/dashboard/items/${item.id}`, "PUT", { marked });
      await refreshDependencies();
      byId(heading).focus();
      const messages = { Resolve: "Blocker resolved.", Reopen: "Blocker reopened.", Pin: "Note pinned.", Unpin: "Note unpinned." };
      notify(messages[label]);
    }));
    mark.setAttribute("aria-label", `${label}: ${item.body.slice(0, 120)}`);
    actions.append(source(item, item.event_id ? "View source" : "View meeting"), mark);
    row.append(copy, actions);
    return row;
  }

  function fill(id, items, render, emptyText) {
    const rows = items.map(render);
    if (!rows.length && emptyText) rows.push(node("li", emptyText, "dashboard-empty"));
    byId(id).replaceChildren(...rows);
  }

  function options(select, items, label) {
    select.replaceChildren(new Option(label, ""), ...items.map(item => new Option(item.body, item.id)));
  }

  function renderGraph(edges) {
    const items = new Map(openBlockers.map(item => [item.id, item]));
    const groups = Map.groupBy(edges, edge => edge.blocker_id);
    fill("blocker-graph", [...groups], ([blockerId, links]) => {
      const group = node("li", null, "dependency-group");
      const blocked = items.get(blockerId);
      const waitingOn = node("ul", null, "dependency-targets");
      for (const edge of links) {
        const target = items.get(edge.waits_for_id);
        const pair = node("li", null, "dependency-target");
        const remove = button("Unlink", () => void run(async () => {
          await request(`${workspacePath()}/dashboard/dependencies/${blockerId}/${target.id}`, "PUT", { linked: false });
          await refreshDependencies();
          byId("dependency-title").focus();
          notify("Dependency removed.");
        }));
        remove.setAttribute("aria-label", `Unlink ${blocked.body} from ${target.body}`);
        pair.append(source(target, target.body));
        pair.append(remove);
        waitingOn.append(pair);
      }
      const arrow = node("span", "→", "dependency-arrow");
      arrow.setAttribute("aria-hidden", "true");
      const branch = node("div");
      branch.append(node("p", "Waiting on", "dependency-label"), waitingOn);
      const root = node("div", null, "dependency-root");
      root.append(node("p", "Blocked item", "dependency-label"), source(blocked, blocked.body));
      group.append(root, arrow, branch);
      return group;
    }, "No blocker dependencies linked yet.");
    byId("link-blockers").hidden = openBlockers.length < 2;
    options(blocker, openBlockers, "Select a blocker");
    options(prerequisite, openBlockers, "Select a blocker");
  }

  async function load() {
    const data = await request(`${workspacePath()}/dashboard`);
    openBlockers = data.blockers;
    byId("open-blocker-total").textContent = data.blockers.length;
    byId("resolved-blocker-total").textContent = data.resolved_count;
    byId("important-note-total").textContent = data.important_notes.length;
    const openRow = item => itemRow(item, "Resolve", true, "open-blockers-title");
    fill("open-blocker-list", data.blockers.slice(0, 6), openRow, "No open blockers in this workspace.");
    fill("older-blocker-list", data.blockers.slice(6), openRow);
    byId("older-blockers").hidden = data.blockers.length <= 6;
    fill("resolved-blocker-list", data.resolved, item => itemRow(item, "Reopen", false, "open-blockers-title"));
    byId("resolved-blockers").hidden = data.resolved.length === 0;
    fill("important-note-list", data.important_notes, item => itemRow(item, "Unpin", false, "important-notes-title"),
      "Pin a recent meeting note to keep it here.");
    fill("recent-note-list", data.recent_notes, item => itemRow(item, "Pin", true, "important-notes-title"));
    byId("recent-notes").hidden = data.recent_notes.length === 0;
    renderGraph(data.dependencies);
  }

  async function loadTickets({ focusTicket = true } = {}) {
    const requestId = ++ticketRequest;
    const connector = ticketConnector.value;
    const status = byId("ticket-status");
    if (!demo) byId("recent-ticket-list").replaceChildren();
    byId("ticket-integrations").hidden = Boolean(connector);
    if (!connector && !demo) {
      status.textContent = "Enable a Jira connector for recent tickets.";
      return;
    }
    status.textContent = demo ? "Loading release tickets…" : "Loading Jira tickets…";
    try {
      const tickets = await request(demo ? "/tickets" : `${workspacePath()}/dashboard/tickets/${encodeURIComponent(connector)}`);
      if (requestId !== ticketRequest) return;
      status.textContent = demo ? "Fictional release tickets" : tickets.length ? `${connector} · Last 14 days` : "No Jira tickets created in the last 14 days.";
      fill("recent-ticket-list", tickets, ticket => {
        const row = node("li", null, "dashboard-ticket");
        if (demo) {
          const detail = node("details", null, "demo-ticket");
          const title = node("summary", `${ticket.key} · ${ticket.title}`);
          detail.open = new URLSearchParams(location.search).get("ticket") === ticket.key;
          detail.append(title, node("p", ticket.description));
          row.append(detail, node("p", `${ticket.status} · ${ticket.owner}`, "panel-note"));
          if (detail.open && focusTicket) requestAnimationFrame(() => title.focus());
          return row;
        }
        const link = node("a", `${ticket.key} · ${ticket.title}`);
        link.href = ticket.url;
        link.target = "_blank";
        link.rel = "noopener noreferrer";
        row.append(link, node("p", `${ticket.status} · ${dateFormat.format(new Date(ticket.created_at))}`, "panel-note"));
        return row;
      });
    } catch (error) {
      if (requestId !== ticketRequest) return;
      status.textContent = error.message;
    }
  }

  async function refreshDependencies() {
    await Promise.all([load(), demo ? loadTickets({ focusTicket: false }) : null]);
  }

  blocker.addEventListener("change", () => {
    options(prerequisite, openBlockers.filter(item => item.id !== blocker.value), "Select a blocker");
  });
  dependencyForm.addEventListener("submit", event => {
    event.preventDefault();
    void run(async () => {
      await request(`${workspacePath()}/dashboard/dependencies/${blocker.value}/${prerequisite.value}`, "PUT", { linked: true });
      await refreshDependencies();
      byId("link-blockers").open = false;
      byId("dependency-title").focus();
      notify("Dependency linked.");
    });
  });
  ticketConnector.addEventListener("change", () => void loadTickets());

  return {
    load,
    loadTickets,
    setTicketConnectors(connectors) {
      const previous = ticketConnector.value;
      const jira = connectors.filter(item => item.kind === "jira" && item.enabled && item.operator_approved);
      ticketConnector.replaceChildren(...jira.map(item => new Option(item.name, item.name)));
      if (jira.some(item => item.name === previous)) ticketConnector.value = previous;
      byId("ticket-connector-field").hidden = jira.length < 2;
      void loadTickets();
    },
  };
}
