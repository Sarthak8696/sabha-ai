"""Durable fictional tickets and reporting lines for isolated demo workspaces."""

from sabha.organization import ReportingGraph


PEOPLE = (
    ("person:maya", "Maya", "Head of Engineering", None),
    ("person:priya", "Priya", "Release Engineering Lead", "person:maya"),
    ("person:lee", "Lee", "Platform Engineer", "person:priya"),
    ("person:aarav", "Aarav", "Release Engineer", "person:priya"),
)
TICKETS = (
    ("REL-218", "Checkout rollout", "person:priya", "Blocked",
     "The build passed preliminary checks. Once staging access is marked resolved, Priya should run the "
     "staging rollout verification and record the outcome before confirming the rollout.",
     "Run the Checkout staging verification and record the outcome."),
    ("PLAT-71", "Staging access", "person:lee", "In progress",
     "Platform is waiting on approval for the staging service account.", None),
    ("PAY-104", "Payments smoke test", "person:lee", "Blocked",
     "The test is ready to run once Security signs off.", "Run the Payments smoke test and record the outcome."),
    ("SEC-56", "Security sign-off", "person:priya", "In review",
     "Review the sandbox test permissions before running the Payments smoke test.", None),
    ("SEARCH-32", "Search latency regression", "person:priya", "Done",
     "Staging search p95 fell from 900 ms to 230 ms after restoring query caching. "
     "Production rollout has no recorded date.", None),
    ("SUP-19", "Support handoff", "person:lee", "In progress",
     "Lee is drafting the support checklist. Priya will review it after the Checkout rollout is confirmed.", None),
    ("REL-219", "Checkout runbook update", "person:aarav", "In progress",
     "Aarav is updating the Checkout rollback steps in the release runbook.", None),
    ("REL-220", "Launch go/no-go review", "person:maya", "In review",
     "Maya is preparing the go/no-go review for the Checkout launch and needs the staging verification result.",
     None),
)
GITLAB_ISSUES = (
    ("checkout-web#41", "Cart total rounds incorrectly with mixed tax rates", "person:aarav", "Open",
     "Carts that mix two tax rates show a total that is one cent off.", "checkout-web"),
    ("checkout-web#44", "Flaky checkout end-to-end test on staging", "person:lee", "Open",
     "The end-to-end test fails about one run in five on staging.", "checkout-web"),
    ("platform-infra#12", "Rotate the staging service account credentials", "person:lee", "Open",
     "The credentials rotate once Platform has approval for the staging service account.", "platform-infra"),
)
DEMO_CONNECTORS = (
    ("jira", "jira", "Release and planning tickets in projects REL, PLAT, PAY, SEC, SEARCH and SUP.", "1",
     "https://jira.demo.example"),
    ("gitlab", "gitlab", "Code issues in the checkout-web and platform-infra repositories.", "1",
     "https://gitlab.demo.example"),
)
CONNECTOR_TOOLS = ["search", "issue", "create_issue"]


class PersonNotFound(LookupError):
    pass


class ReportingCycle(ValueError):
    pass


class DemoRecords:
    def __init__(self, store, workspace_id):
        self.store = store
        self.workspace_id = workspace_id
        self.workspaces_table = store.table("demo_record_workspaces")
        self.people_table = store.table("demo_people")
        self.tickets_table = store.table("demo_tickets")
        self.connectors_table = store.table("demo_connectors")

    @classmethod
    def initialize(cls, store):
        tables = cls(store, None)
        with store.connect() as db:
            db.execute(f"""CREATE TABLE IF NOT EXISTS {tables.workspaces_table} (
                workspace_id TEXT PRIMARY KEY
            )""")
            db.execute(f"""CREATE TABLE IF NOT EXISTS {tables.people_table} (
                workspace_id TEXT NOT NULL REFERENCES {tables.workspaces_table}(workspace_id) ON DELETE CASCADE,
                id TEXT NOT NULL, name TEXT NOT NULL, role TEXT NOT NULL, manager_id TEXT,
                PRIMARY KEY (workspace_id, id),
                FOREIGN KEY (workspace_id, manager_id) REFERENCES {tables.people_table}(workspace_id, id),
                CHECK (manager_id <> id)
            )""")
            tables._ensure_tickets(db)
            db.execute(f"""CREATE TABLE IF NOT EXISTS {tables.connectors_table} (
                workspace_id TEXT NOT NULL REFERENCES {tables.workspaces_table}(workspace_id) ON DELETE CASCADE,
                name TEXT NOT NULL, kind TEXT NOT NULL, description TEXT NOT NULL, version TEXT NOT NULL,
                url TEXT NOT NULL, enabled INTEGER NOT NULL DEFAULT 1,
                PRIMARY KEY (workspace_id, name)
            )""")

    def _create_tickets_sql(self):
        return f"""CREATE TABLE IF NOT EXISTS {self.tickets_table} (
                workspace_id TEXT NOT NULL REFERENCES {self.workspaces_table}(workspace_id) ON DELETE CASCADE,
                key TEXT NOT NULL, title TEXT NOT NULL, owner_id TEXT, status TEXT NOT NULL,
                description TEXT NOT NULL, verification_step TEXT, created_at TEXT NOT NULL,
                tracker TEXT NOT NULL DEFAULT 'jira', project TEXT NOT NULL DEFAULT '',
                reporter TEXT, request_id TEXT, source_room_id TEXT, source_event_id TEXT,
                PRIMARY KEY (workspace_id, key),
                FOREIGN KEY (workspace_id, owner_id) REFERENCES {self.people_table}(workspace_id, id)
            )"""

    def _ensure_tickets(self, db):
        """Create the ticket table, upgrading a table written by an earlier version in place."""
        db.execute(self._create_tickets_sql())
        if self.store.postgres_dsn:
            for column in ("tracker TEXT NOT NULL DEFAULT 'jira'", "project TEXT NOT NULL DEFAULT ''",
                           "reporter TEXT", "request_id TEXT", "source_room_id TEXT", "source_event_id TEXT"):
                db.execute(f"ALTER TABLE {self.tickets_table} ADD COLUMN IF NOT EXISTS {column}")
            db.execute(f"ALTER TABLE {self.tickets_table} ALTER COLUMN owner_id DROP NOT NULL")
            db.execute(f"UPDATE {self.tickets_table} SET project = split_part(key, '-', 1) WHERE project = ''")
        else:
            columns = {row[1]: row[3] for row in db.execute(f"PRAGMA table_info({self.tickets_table})")}
            if "tracker" not in columns or columns["owner_id"]:
                self._rebuild_tickets(db)
        db.execute(f"""CREATE UNIQUE INDEX IF NOT EXISTS demo_tickets_request
            ON {self.tickets_table} (workspace_id, request_id)""")

    def _rebuild_tickets(self, db):
        # SQLite cannot drop NOT NULL in place, so copy the rows through a replacement table atomically.
        db.execute("BEGIN IMMEDIATE")
        existing = db.execute(f"SELECT * FROM {self.tickets_table}").fetchall()
        names = [row[1] for row in db.execute(f"PRAGMA table_info({self.tickets_table})")]
        db.execute(f"DROP TABLE {self.tickets_table}")
        db.execute(self._create_tickets_sql())
        for values in existing:
            row = dict(zip(names, values))
            row.setdefault("tracker", "jira")
            row["project"] = row.get("project") or row["key"].rsplit("-", 1)[0]
            self.store.execute(db, f"INSERT INTO {self.tickets_table} ({', '.join(row)}) "
                               f"VALUES ({', '.join('?' * len(row))})", list(row.values()))

    def bootstrap(self, created_at):
        with self.store.connect() as db:
            if self.store.execute(db, f"SELECT 1 FROM {self.workspaces_table} WHERE workspace_id = ?",
                                  (self.workspace_id,)).fetchone():
                self.ensure_connectors(db)
                return
            inserted = self.store.execute(db, f"""INSERT INTO {self.workspaces_table} (workspace_id)
                VALUES (?) ON CONFLICT DO NOTHING""", (self.workspace_id,))
            if not inserted.rowcount:
                return
            for person in PEOPLE:
                self.store.execute(db, f"""INSERT INTO {self.people_table} (workspace_id, id, name, role, manager_id)
                    VALUES (?, ?, ?, ?, ?)""", (self.workspace_id, *person))
            for ticket in TICKETS:
                self._insert_ticket(db, ticket, created_at, "jira", ticket[0].rsplit("-", 1)[0])
            for *ticket, project in GITLAB_ISSUES:
                self._insert_ticket(db, (*ticket, None), created_at, "gitlab", project)
            self.ensure_connectors(db)

    def ensure_connectors(self, db):
        """Give a run its demo connectors, including a run created before they existed."""
        present = {name for (name,) in self.store.execute(
            db, f"SELECT name FROM {self.connectors_table} WHERE workspace_id = ?", (self.workspace_id,))}
        for connector in DEMO_CONNECTORS:
            if connector[0] in present:
                continue
            self.store.execute(db, f"""INSERT INTO {self.connectors_table}
                (workspace_id, name, kind, description, version, url, enabled) VALUES (?, ?, ?, ?, ?, ?, 1)
                ON CONFLICT DO NOTHING""", (self.workspace_id, *connector))

    def connectors(self, db):
        rows = self.store.execute(db, f"""SELECT name, kind, description, version, url, enabled
            FROM {self.connectors_table} WHERE workspace_id = ? ORDER BY name""", (self.workspace_id,))
        return [{"name": name, "kind": kind, "description": description, "version": version, "url": url,
                 "enabled": bool(enabled), "operator_approved": True, "allowed_tools": list(CONNECTOR_TOOLS)}
                for name, kind, description, version, url, enabled in rows]

    def set_connector_enabled(self, name, enabled):
        with self.store.connect() as db:
            return self.store.execute(db, f"""UPDATE {self.connectors_table} SET enabled = ?
                WHERE workspace_id = ? AND name = ?""", (int(enabled), self.workspace_id, name)).rowcount == 1

    def _insert_ticket(self, db, ticket, created_at, tracker, project):
        self.store.execute(db, f"""INSERT INTO {self.tickets_table}
            (workspace_id, key, title, owner_id, status, description, verification_step, created_at, tracker, project)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""", (self.workspace_id, *ticket, created_at, tracker, project))

    def people(self, db):
        fields = ("id", "name", "role", "manager_id")
        rows = self.store.execute(db, f"""SELECT id, name, role, manager_id FROM {self.people_table}
            WHERE workspace_id = ? ORDER BY name, id""", (self.workspace_id,))
        return [dict(zip(fields, row)) for row in rows]

    def tickets(self, db):
        fields = ("key", "title", "owner_id", "owner", "status", "description", "verification_step", "created_at",
                  "tracker", "project", "reporter")
        rows = self.store.execute(db, f"""SELECT t.key, t.title, t.owner_id, COALESCE(p.name, 'Unassigned'),
            t.status, t.description, t.verification_step, t.created_at, t.tracker, t.project, t.reporter
            FROM {self.tickets_table} t LEFT JOIN {self.people_table} p
            ON p.workspace_id = t.workspace_id AND p.id = t.owner_id
            WHERE t.workspace_id = ? ORDER BY t.key""", (self.workspace_id,))
        return [dict(zip(fields, row)) for row in rows]

    def set_manager(self, person_id, manager_id):
        with self.store.connect() as db:
            # Serialize edits so concurrent assignments cannot combine into a cycle.
            self.store.execute(db, f"""UPDATE {self.workspaces_table} SET workspace_id = workspace_id
                WHERE workspace_id = ?""", (self.workspace_id,))
            graph = ReportingGraph(self.people(db))
            if person_id not in graph.people or (manager_id is not None and manager_id not in graph.people):
                raise PersonNotFound
            if manager_id == person_id or (manager_id is not None and any(
                manager["id"] == person_id for manager in graph.management_chain(manager_id)
            )):
                raise ReportingCycle("That reporting line would create a cycle.")
            self.store.execute(db, f"""UPDATE {self.people_table} SET manager_id = ?
                WHERE workspace_id = ? AND id = ?""", (manager_id, self.workspace_id, person_id))
