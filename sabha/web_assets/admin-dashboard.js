import { brandGlyph, brandKinds } from "./brand-glyph.js";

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
  const views = [...document.querySelectorAll("[data-dashboard-view]")];
  const links = [...document.querySelectorAll("[data-dashboard-link]")];
  const headings = new Map([["blockers", "open-blockers-title"], ["notes", "important-notes-title"], ["tickets", "tickets-title"]]);
  if (demo) headings.set("people", "people-title");
  const dependencyForm = byId("dependency-form");
  const blocker = dependencyForm.elements.blocker;
  const prerequisite = dependencyForm.elements.prerequisite;
  const ticketConnector = byId("ticket-connector");
  const reportingForm = byId("reporting-line-form");
  let openBlockers = [];
  let people = [];
  let ticketRequest = 0;

  function source(item, label = "View source") {
    const open = button(label, () => void run(() => openRecord(item.room_id, item.event_id)), "text-action");
    if (label !== item.body) open.setAttribute("aria-label", `${label}: ${item.body.slice(0, 120)}`);
    return open;
  }

  function marker(item, label, marked, heading) {
    const mark = button(label, () => void run(async () => {
      await request(`${workspacePath()}/dashboard/items/${item.id}`, "PUT", { marked });
      await refreshDependencies();
      byId(heading).focus();
      const messages = { Resolve: "Blocker resolved.", Reopen: "Blocker reopened.", Pin: "Note pinned.", Unpin: "Note unpinned." };
      notify(messages[label]);
    }));
    mark.setAttribute("aria-label", `${label}: ${item.body.slice(0, 120)}`);
    return mark;
  }

  function itemRow(item, label, marked, heading) {
    const row = node("li", null, "dashboard-entry");
    const copy = node("div", null, "dashboard-entry-copy");
    copy.append(node("p", item.body, "item-body"),
      node("p", `${item.meeting} · ${item.speaker} · ${dateFormat.format(new Date(item.created_at))}`, "panel-note"));
    const actions = node("div", null, "dashboard-entry-actions");
    actions.append(source(item, item.event_id ? "View source" : "View meeting"), marker(item, label, marked, heading));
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

  function renderOverview({ blockers, resolved_count: resolved, important_notes: notes, dependencies }) {
    const open = blockers.length;
    const total = open + resolved;
    byId("open-blocker-total").textContent = open;
    byId("resolved-blocker-total").textContent = resolved;
    byId("blocker-total").textContent = total;
    const ring = byId("blocker-ring");
    ring.style.setProperty("--open-share", `${total ? open / total * 100 : 0}%`);
    ring.dataset.empty = String(total === 0);

    const items = new Map(blockers.map(item => [item.id, item]));
    const groups = Map.groupBy(dependencies, edge => edge.blocker_id);
    const downstream = Map.groupBy(dependencies, edge => edge.waits_for_id);
    const priority = blockers.filter(item => !groups.has(item.id))
      .sort((left, right) => (downstream.get(right.id)?.length ?? 0) - (downstream.get(left.id)?.length ?? 0));
    fill("attention-list", priority.slice(0, 3), item => {
      const row = node("li", null, "attention-row");
      const copy = node("div", null, "attention-copy");
      const affected = downstream.get(item.id) ?? [];
      const note = affected.length > 1 ? `Blocks ${affected.length} items`
        : affected.length ? `Blocks ${items.get(affected[0].blocker_id).body}` : `${item.speaker} · ${item.meeting}`;
      copy.append(source(item, item.body), node("p", note));
      row.append(copy, marker(item, "Resolve", true, "attention-title"));
      return row;
    }, "No open blockers need attention.");
    fill("overview-graph", [...groups].slice(0, 3), ([itemId, edges]) => {
      const row = node("li", null, "overview-edge");
      const needed = items.get(edges[0].waits_for_id);
      const destination = node("div", null, "edge-destination");
      destination.append(source(needed, needed.body));
      if (edges.length > 1) destination.append(node("small", `+${edges.length - 1} more`));
      row.append(source(items.get(itemId), items.get(itemId).body), node("span", "waits on", "edge-relation"), destination);
      return row;
    }, "No active dependency links.");
    fill("overview-note-list", notes.slice(0, 2), item => {
      const row = node("li", null, "overview-note");
      row.append(source(item, item.body), node("p", `${item.speaker} · ${item.meeting}`));
      return row;
    }, "Pin a meeting note to keep it here.");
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
    renderOverview(data);
    const openRow = item => itemRow(item, "Resolve", true, "open-blockers-title");
    fill("open-blocker-list", data.blockers.slice(0, 6), openRow, "No open blockers in this workspace.");
    fill("older-blocker-list", data.blockers.slice(6), openRow);
    byId("older-blockers").hidden = data.blockers.length <= 6;
    fill("resolved-blocker-list", data.resolved, item => itemRow(item, "Reopen", false, "open-blockers-title"));
    byId("resolved-blockers").hidden = data.resolved.length === 0;
    fill("important-note-list", data.important_notes, item => itemRow(item, "Unpin", false, "important-notes-title"),
      "Pin a recent meeting note to keep it here.");
    fill("recent-note-list", data.recent_notes, item => itemRow(item, "Pin", true, "important-notes-title"),
      "No unpinned meeting notes yet.");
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
      status.textContent = demo ? "Fictional tickets in Jira and GitLab, newest first. Ask Sabha AI in the meeting room to add one."
        : tickets.length ? `${connector} · Last 14 days` : "No Jira tickets created in the last 14 days.";
      if (demo) tickets.sort((a, b) => b.created_at.localeCompare(a.created_at));
      fill("recent-ticket-list", tickets, ticket => {
        const row = node("li", null, "dashboard-ticket");
        const state = node("span", ticket.status, "ticket-state");
        state.dataset.ticketStatus = ticket.status.toLowerCase();
        if (demo) {
          const detail = node("details", null, "demo-ticket");
          const title = node("summary", `${ticket.key} · ${ticket.title}`);
          detail.open = new URLSearchParams(location.search).get("ticket") === ticket.key;
          detail.append(title, node("p", ticket.description));
          const metadata = node("div", null, "ticket-metadata");
          const where = node("span", null, "panel-note");
          if (brandKinds.has(ticket.tracker)) {
            const mark = node("span", null, "tracker-mark");
            mark.dataset.tracker = ticket.tracker;
            mark.append(brandGlyph(ticket.tracker));
            where.append(mark);
          }
          where.append(`${ticket.tracker === "gitlab" ? "GitLab" : "Jira"} · ${ticket.project} · ${ticket.owner}`);
          metadata.append(state, where);
          if (ticket.reporter) detail.append(node("p", `Opened by ${ticket.reporter} in the meeting room.`, "panel-note"));
          row.append(detail, metadata);
          if (detail.open && focusTicket) requestAnimationFrame(() => title.focus());
          return row;
        }
        const link = node("a", `${ticket.key} · ${ticket.title}`);
        link.href = ticket.url;
        link.target = "_blank";
        link.rel = "noopener noreferrer";
        const metadata = node("div", null, "ticket-metadata");
        metadata.append(state, node("span", dateFormat.format(new Date(ticket.created_at)), "panel-note"));
        row.append(link, metadata);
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

  function setManagerOptions() {
    const person = people.find(item => item.id === reportingForm.elements.person.value);
    const manager = reportingForm.elements.manager;
    manager.replaceChildren(new Option("No manager recorded", ""),
      ...people.filter(item => item.id !== person?.id).map(item => new Option(item.name, item.id)));
    manager.value = person?.manager_id ?? "";
  }

  async function loadPeople() {
    people = await request("/people");
    const select = reportingForm.elements.person;
    const previous = select.value;
    select.replaceChildren(...people.map(item => new Option(item.name, item.id)));
    if (people.some(item => item.id === previous)) select.value = previous;
    setManagerOptions();
    const groups = Map.groupBy(people, item => item.manager_id);
    const seen = new Set();
    function branch(person) {
      const row = node("li");
      const profile = node("div", null, "people-profile");
      profile.id = `roster-${person.id}`;
      profile.tabIndex = -1;
      profile.append(node("strong", person.name), node("p", person.role, "panel-note"));
      row.append(profile);
      seen.add(person.id);
      const reports = (groups.get(person.id) ?? []).filter(item => !seen.has(item.id));
      if (reports.length) {
        const children = node("ul", null, "people-tree");
        children.append(...reports.map(branch));
        row.append(children);
      }
      return row;
    }
    const known = new Set(people.map(person => person.id));
    const roots = people.filter(person => !known.has(person.manager_id)).map(branch);
    const other = [];
    for (const person of people) if (!seen.has(person.id)) other.push(branch(person));
    byId("workspace-people").replaceChildren(...roots, ...other);
  }

  reportingForm.elements.person.addEventListener("change", setManagerOptions);
  reportingForm.addEventListener("submit", event => {
    event.preventDefault();
    if (!demo) return;
    void run(async () => {
      const personId = reportingForm.elements.person.value;
      await request(`/people/${encodeURIComponent(personId)}/manager`, "PUT",
        { manager_id: reportingForm.elements.manager.value || null });
      await loadPeople();
      byId(`roster-${personId}`)?.focus();
      notify("Reporting line saved.");
    });
  });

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
    loadPeople,
    showView(hash) {
      const requested = hash.slice(1);
      const active = headings.has(requested) ? requested : "overview";
      for (const view of views) view.hidden = view.dataset.dashboardView !== active;
      for (const link of links) {
        if (link.dataset.dashboardLink === active) link.setAttribute("aria-current", "page");
        else link.removeAttribute("aria-current");
      }
      if (active === "people") {
        const person = new URLSearchParams(location.search).get("person");
        const profile = person && byId(`roster-${person}`);
        if (profile) requestAnimationFrame(() => profile.focus());
      }
      return byId(headings.get(active) ?? "overview-title");
    },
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
