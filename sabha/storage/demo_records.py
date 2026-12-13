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
)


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
            db.execute(f"""CREATE TABLE IF NOT EXISTS {tables.tickets_table} (
                workspace_id TEXT NOT NULL REFERENCES {tables.workspaces_table}(workspace_id) ON DELETE CASCADE,
                key TEXT NOT NULL, title TEXT NOT NULL, owner_id TEXT NOT NULL, status TEXT NOT NULL,
                description TEXT NOT NULL, verification_step TEXT, created_at TEXT NOT NULL,
                PRIMARY KEY (workspace_id, key),
                FOREIGN KEY (workspace_id, owner_id) REFERENCES {tables.people_table}(workspace_id, id)
            )""")

    def bootstrap(self, created_at):
        with self.store.connect() as db:
            if self.store.execute(db, f"SELECT 1 FROM {self.workspaces_table} WHERE workspace_id = ?",
                                  (self.workspace_id,)).fetchone():
                return
            inserted = self.store.execute(db, f"""INSERT INTO {self.workspaces_table} (workspace_id)
                VALUES (?) ON CONFLICT DO NOTHING""", (self.workspace_id,))
            if not inserted.rowcount:
                return
            for person in PEOPLE:
                self.store.execute(db, f"""INSERT INTO {self.people_table} (workspace_id, id, name, role, manager_id)
                    VALUES (?, ?, ?, ?, ?)""", (self.workspace_id, *person))
            for ticket in TICKETS:
                self.store.execute(db, f"""INSERT INTO {self.tickets_table}
                    (workspace_id, key, title, owner_id, status, description, verification_step, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)""", (self.workspace_id, *ticket, created_at))

    def people(self, db):
        fields = ("id", "name", "role", "manager_id")
        rows = self.store.execute(db, f"""SELECT id, name, role, manager_id FROM {self.people_table}
            WHERE workspace_id = ? ORDER BY name, id""", (self.workspace_id,))
        return [dict(zip(fields, row)) for row in rows]

    def tickets(self, db):
        fields = ("key", "title", "owner_id", "owner", "status", "description", "verification_step", "created_at")
        rows = self.store.execute(db, f"""SELECT t.key, t.title, t.owner_id, p.name, t.status, t.description,
            t.verification_step, t.created_at FROM {self.tickets_table} t JOIN {self.people_table} p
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
