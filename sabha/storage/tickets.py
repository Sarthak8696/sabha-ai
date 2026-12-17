"""Create, find and read tickets in a fictional workspace's trackers."""

from datetime import datetime, timezone
from uuid import NAMESPACE_URL, uuid4, uuid5

TRACKERS = ("jira", "gitlab")
DEFAULT_STATUS = {"jira": "To do", "gitlab": "Open"}
SEPARATOR = {"jira": "-", "gitlab": "#"}
TITLE_LIMIT = 200
DESCRIPTION_LIMIT = 2000
FIELDS = ("key", "title", "tracker", "project", "owner_id", "owner", "status", "description", "reporter",
          "created_at")


class TicketLimitReached(RuntimeError):
    pass


class TicketBook:
    """Tickets for one workspace. Every method takes the caller's open connection, because the
    meeting turn that calls these already holds SQLite's write lock."""

    def __init__(self, store, workspace_id):
        self.store = store
        self.workspace_id = workspace_id
        self.tickets = store.table("demo_tickets")
        self.people = store.table("demo_people")

    def _select(self, db, where="", params=(), tail=""):
        rows = self.store.execute(db, f"""SELECT t.key, t.title, t.tracker, t.project, t.owner_id,
            COALESCE(p.name, 'Unassigned'), t.status, t.description, t.reporter, t.created_at
            FROM {self.tickets} t LEFT JOIN {self.people} p
            ON p.workspace_id = t.workspace_id AND p.id = t.owner_id
            WHERE t.workspace_id = ? {where} {tail}""", (self.workspace_id, *params))
        return [dict(zip(FIELDS, row)) for row in rows]

    def projects(self, db, tracker):
        rows = self.store.execute(db, f"""SELECT DISTINCT project FROM {self.tickets}
            WHERE workspace_id = ? AND tracker = ? ORDER BY project""", (self.workspace_id, tracker))
        return sorted(row[0] for row in rows)

    def search(self, db, tracker, query="", status=None, limit=10):
        where, params = "AND t.tracker = ?", [tracker]
        for word in query.casefold().split():
            where += " AND LOWER(t.title || ' ' || t.description || ' ' || t.key) LIKE ?"
            params.append(f"%{word}%")
        if status:
            where += " AND LOWER(t.status) = ?"
            params.append(status.casefold())
        return self._select(db, where, params, "ORDER BY t.key")[:limit]

    def get(self, db, tracker, key):
        found = self._select(db, "AND t.tracker = ? AND t.key = ?", (tracker, key))
        return found[0] if found else None

    def create(self, db, tracker, project, title, description, owner_id, reporter, room_id, event_id, *, limit):
        if tracker not in TRACKERS:
            raise ValueError(f"Unknown tracker: {tracker}")
        if not isinstance(title, str):
            raise ValueError("The title must be text.")
        if description is not None and not isinstance(description, str):
            raise ValueError("The description must be text.")
        title = " ".join(title.split())
        description = (description or "").strip()
        if not title:
            raise ValueError("A ticket needs a title.")
        if len(title) > TITLE_LIMIT:
            raise ValueError(f"The title is longer than {TITLE_LIMIT} characters.")
        if len(description) > DESCRIPTION_LIMIT:
            raise ValueError(f"The description is longer than {DESCRIPTION_LIMIT} characters.")
        if project not in self.projects(db, tracker):
            raise ValueError(f"Unknown project: {project}")
        if owner_id is not None and not self.store.execute(
            db, f"SELECT 1 FROM {self.people} WHERE workspace_id = ? AND id = ?", (self.workspace_id, owner_id),
        ).fetchone():
            raise ValueError(f"Unknown owner: {owner_id}")
        seed = event_id or str(uuid4())
        request_id = str(uuid5(NAMESPACE_URL, f"{self.workspace_id}:{seed}:{tracker}:{title.casefold()}"))
        for _ in range(3):
            if existing := self._by_request(db, request_id):
                return {**existing, "created": False}
            used = self.store.execute(db, f"""SELECT COUNT(*) FROM {self.tickets}
                WHERE workspace_id = ? AND request_id IS NOT NULL""", (self.workspace_id,)).fetchone()[0]
            if used >= limit:
                raise TicketLimitReached(f"This demo run has reached its limit of {limit} tickets created by Sabha AI.")
            key = f"{project}{SEPARATOR[tracker]}{self._next_number(db, tracker, project)}"
            inserted = self.store.execute(db, f"""INSERT INTO {self.tickets}
                (workspace_id, key, title, owner_id, status, description, verification_step, created_at,
                 tracker, project, reporter, request_id, source_room_id, source_event_id)
                VALUES (?, ?, ?, ?, ?, ?, NULL, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT DO NOTHING""",
                (self.workspace_id, key, title, owner_id, DEFAULT_STATUS[tracker], description,
                 datetime.now(timezone.utc).isoformat(), tracker, project, reporter, request_id, room_id,
                 event_id))
            if inserted.rowcount:
                return {**self.get(db, tracker, key), "created": True}
        raise RuntimeError("Could not allocate a ticket key.")

    def _by_request(self, db, request_id):
        found = self._select(db, "AND t.request_id = ?", (request_id,))
        return found[0] if found else None

    def _next_number(self, db, tracker, project):
        rows = self.store.execute(db, f"""SELECT key FROM {self.tickets}
            WHERE workspace_id = ? AND tracker = ? AND project = ?""", (self.workspace_id, tracker, project))
        numbers = [int(key.rsplit(SEPARATOR[tracker], 1)[1]) for (key,) in rows
                   if key.rsplit(SEPARATOR[tracker], 1)[-1].isdigit()]
        return max(numbers, default=0) + 1
