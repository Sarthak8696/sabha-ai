"""Jira and GitLab stand-ins for the demo.

They expose the same tool interface a live tracker connector would, but read and write the
fictional workspace's own ticket table, on the connection the room turn already holds.
"""

import os
from urllib.parse import quote

from sabha.agent import STRING, Tool, schema
from sabha.connectors.registry import ConnectorRegistration, ConnectorRegistry
from sabha.storage.demo_records import DemoRecords
from sabha.storage.tickets import TicketBook, TicketLimitReached

TICKET_LIMIT_ENV = "SABHA_DEMO_TICKET_LIMIT"
DEFAULT_TICKET_LIMIT = 10
LABELS = {"jira": "Jira", "gitlab": "GitLab"}
UNIT = {"jira": "ticket", "gitlab": "issue"}


def configured_ticket_limit(environ=os.environ):
    raw = environ.get(TICKET_LIMIT_ENV)
    if raw is None:
        return DEFAULT_TICKET_LIMIT
    try:
        limit = int(raw)
    except ValueError:
        limit = 0
    if limit < 1:
        raise ValueError(f"{TICKET_LIMIT_ENV} must be a positive whole number.")
    return limit


class DemoTracker:
    def __init__(self, room, workspace_id, tracker, limit):
        self.room = room
        self.workspace_id = workspace_id
        self.tracker = tracker
        self.limit = limit
        self.book = TicketBook(room.store, workspace_id)

    def _summary(self, ticket):
        url = f"/admin?run={self.workspace_id}&ticket={quote(ticket['key'], safe='')}#tickets"
        return {"key": ticket["key"], "title": ticket["title"], "project": ticket["project"],
                "owner": ticket["owner"], "status": ticket["status"], "url": url}

    def tools(self):
        label = LABELS[self.tracker]
        projects = self.book.projects(self.room.db, self.tracker)
        people = DemoRecords(self.room.store, self.workspace_id).people(self.room.db)
        return [
            Tool("search", f"Search {label} for existing {UNIT[self.tracker]}s by words in the title or "
                 "description, and optionally by status. Returns up to ten matches.",
                 schema({"query": STRING, "status": STRING}), self.search),
            Tool("issue", f"Read one {label} {UNIT[self.tracker]} by its key.", schema({"key": STRING}, "key"),
                 self.issue),
            Tool("create_issue", f"Create a new {label} {UNIT[self.tracker]}. Call it only when a participant "
                 f"clearly asks for one to be created. Returns the key, title, owner and a link to open it.",
                 schema({"project": {"type": "string", "enum": projects, "description": "Where to file it."},
                         "title": {"type": "string", "description": "A short title, at most 200 characters."},
                         "description": {"type": "string", "description": "Optional detail from the meeting."},
                         "assignee": {"type": "string", "enum": [person["name"] for person in people],
                                      "description": "Optional. Leave out when nobody was named."}},
                        "project", "title"),
                 self.create_issue),
        ]

    def search(self, context, query="", status=""):
        found = self.book.search(self.room.db, self.tracker, query, status or None)
        return {"tickets": [self._summary(ticket) for ticket in found]}

    def issue(self, context, key):
        ticket = self.book.get(self.room.db, self.tracker, key.strip())
        if ticket is None:
            return {"error": f"No {UNIT[self.tracker]} with key {key} in {LABELS[self.tracker]}."}
        return {**self._summary(ticket), "description": ticket["description"], "reporter": ticket["reporter"]}

    def create_issue(self, context, project, title, description="", assignee=""):
        owner_id = None
        if assignee is not None and not isinstance(assignee, str):
            return {"created": False, "error": "The assignee must be a person's name."}
        if assignee:
            people = DemoRecords(self.room.store, self.workspace_id).people(self.room.db)
            matches = [person for person in people if person["name"].casefold() == assignee.strip().casefold()]
            if not matches:
                return {"created": False, "error": f"{assignee} is not on this workspace's roster."}
            owner_id = matches[0]["id"]
        try:
            ticket = self.book.create(self.room.db, self.tracker, project, title, description, owner_id,
                                      context.speaker, context.session, context.event_id, limit=self.limit)
        except (ValueError, TicketLimitReached) as error:
            return {"created": False, "error": str(error)}
        summary = {**self._summary(ticket), "tracker": self.tracker}
        self.room.add_action(context.event_id, f"{self.tracker}_create_issue", summary)
        return {"created": ticket["created"], "duplicate": not ticket["created"], **summary}


def build_demo_registry(room, workspace_id, *, ticket_limit=None):
    limit = configured_ticket_limit() if ticket_limit is None else ticket_limit
    records = DemoRecords(room.store, workspace_id)
    records.ensure_connectors(room.db)
    registry = ConnectorRegistry()
    for entry in records.connectors(room.db):
        registration = ConnectorRegistration(entry["name"], entry["description"], entry["version"],
                                             entry["url"], entry["kind"], entry["enabled"])
        registry.register(registration, DemoTracker(room, workspace_id, entry["name"], limit)
                          if entry["enabled"] else None)
    return registry
