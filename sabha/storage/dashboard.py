"""Workspace follow-up state and the dashboard view of recorded meeting notes."""

import json
from datetime import datetime, timezone
from uuid import UUID, uuid5


def initialize_dashboard(store, db):
    db.execute(f"""CREATE TABLE IF NOT EXISTS {store.table('dashboard_item_state')} (
        workspace_id TEXT NOT NULL, item_id TEXT NOT NULL,
        changed_at TEXT NOT NULL, PRIMARY KEY (workspace_id, item_id)
    )""")
    db.execute(f"""CREATE TABLE IF NOT EXISTS {store.table('blocker_dependencies')} (
        workspace_id TEXT NOT NULL, blocker_id TEXT NOT NULL, waits_for_id TEXT NOT NULL,
        PRIMARY KEY (workspace_id, blocker_id, waits_for_id), CHECK (blocker_id <> waits_for_id)
    )""")


class DashboardItemNotFound(LookupError):
    pass


class PendingDependencies(ValueError):
    pass


class DependencyCycle(ValueError):
    pass


def dashboard_item_id(room_id, note_id):
    return str(uuid5(UUID(room_id), note_id))


class WorkspaceDashboard:
    def __init__(self, store, workspace_id):
        self.store = store
        self.workspace_id = str(workspace_id)
        self.states = store.table("dashboard_item_state")
        self.dependencies = store.table("blocker_dependencies")

    def items(self, db, *, include_evidence=False):
        table = self.store.table
        evidence = ", m.body" if include_evidence else ""
        rows = self.store.execute(db, f"""
            SELECT n.id, n.room_id, n.event_id, n.kind, n.body, n.created_at, w.title, m.speaker{evidence}
            FROM {table('workspace_meetings')} AS w
            JOIN {table('notes')} AS n ON n.room_id = w.room_id
            JOIN {table('messages')} AS m ON m.room_id = n.room_id AND m.id = n.event_id
            WHERE w.workspace_id = ? AND n.kind IN ('blocker', 'note')
            """, (self.workspace_id,))
        fields = ("id", "room_id", "event_id", "kind", "body", "created_at", "meeting", "speaker", "marked_at")
        items = {}
        for note_id, room_id, *details in rows:
            item_id = dashboard_item_id(room_id, note_id)
            quote = details.pop() if include_evidence else None
            items[item_id] = dict(zip(fields, (item_id, room_id, *details, None)))
            if include_evidence:
                items[item_id]["quote"] = quote

        # Earlier standups kept blockers in the round without a source event ID.
        recorded = {(item["room_id"], item["body"], item["speaker"])
                    for item in items.values() if item["kind"] == "blocker"}
        legacy = self.store.execute(db, f"""SELECT w.room_id, w.title, w.created_at, r.standup_state
            FROM {table('workspace_meetings')} AS w JOIN {table('rooms')} AS r ON r.id = w.room_id
            WHERE w.workspace_id = ? AND r.standup_state IS NOT NULL""", (self.workspace_id,))
        for room_id, title, created_at, state in legacy:
            for update in json.loads(state).get("updates", ()):
                body = update.get("blocker")
                speaker = update["speaker"]
                if not body or update.get("blocker_event_id") or (room_id, body, speaker) in recorded:
                    continue
                item_id = str(uuid5(UUID(room_id), f"standup-blocker:{speaker}:{body}"))
                items[item_id] = dict(zip(fields, (item_id, room_id, None, "blocker", body,
                                                   created_at, title, speaker, None)))
        markers = self.store.execute(db, f"SELECT item_id, changed_at FROM {self.states} WHERE workspace_id = ?",
                                     (self.workspace_id,))
        for item_id, marked_at in markers:
            if item_id in items:
                items[item_id]["marked_at"] = marked_at
        return items

    def read(self):
        with self.store.connect() as db:
            items = sorted(self.items(db).values(), key=lambda item: (item["created_at"], item["id"]), reverse=True)
            blockers = [item for item in items if item["kind"] == "blocker" and not item["marked_at"]]
            resolved = sorted((item for item in items if item["kind"] == "blocker" and item["marked_at"]),
                              key=lambda item: item["marked_at"], reverse=True)
            open_ids = {item["id"] for item in blockers}
            edges = self.store.execute(db, f"""SELECT blocker_id, waits_for_id FROM {self.dependencies}
                WHERE workspace_id = ? ORDER BY blocker_id, waits_for_id""", (self.workspace_id,))
            return {
                "blockers": blockers,
                "resolved": resolved[:8],
                "resolved_count": len(resolved),
                "important_notes": [item for item in items if item["kind"] == "note" and item["marked_at"]],
                "recent_notes": [item for item in items if item["kind"] == "note" and not item["marked_at"]][:8],
                "dependencies": [{"blocker_id": blocked, "waits_for_id": waiting} for blocked, waiting in edges
                                 if blocked in open_ids and waiting in open_ids],
            }

    def mark(self, item_id, marked, *, require_clear_dependencies=False):
        item_id = str(item_id)
        with self.store.connect() as db:
            item = self.items(db).get(item_id)
            if item is None:
                raise DashboardItemNotFound
            if item["kind"] == "blocker":
                self.store.room(db, item["room_id"]).lock()
                if marked and require_clear_dependencies and self.store.execute(db, f"""
                    SELECT 1 FROM {self.dependencies} d LEFT JOIN {self.states} s
                        ON s.workspace_id = d.workspace_id AND s.item_id = d.waits_for_id
                    WHERE d.workspace_id = ? AND d.blocker_id = ? AND s.item_id IS NULL
                    """, (self.workspace_id, item_id)).fetchone():
                    raise PendingDependencies
            if marked:
                self.store.execute(db, f"""INSERT INTO {self.states} (workspace_id, item_id, changed_at)
                    VALUES (?, ?, ?) ON CONFLICT (workspace_id, item_id) DO NOTHING""",
                                   (self.workspace_id, item_id, datetime.now(timezone.utc).isoformat()))
            else:
                self.store.execute(db, f"DELETE FROM {self.states} WHERE workspace_id = ? AND item_id = ?",
                                   (self.workspace_id, item_id))

    def set_dependency(self, blocker_id, waits_for_id, linked):
        pair = (str(blocker_id), str(waits_for_id))
        if pair[0] == pair[1]:
            raise DependencyCycle("A blocker cannot wait on itself.")
        with self.store.connect() as db:
            items = self.items(db)
            if linked:
                if any(item_id not in items or items[item_id]["kind"] != "blocker" for item_id in pair):
                    raise DashboardItemNotFound
                if self.store.postgres_dsn:
                    self.store.execute(db, "SELECT pg_advisory_xact_lock(hashtextextended(?, 0))",
                                       (self.workspace_id,))
                for room_id in sorted({items[item_id]["room_id"] for item_id in pair}):
                    self.store.room(db, room_id).lock()
                if self.store.execute(db, f"""SELECT 1 FROM {self.states}
                    WHERE workspace_id = ? AND item_id IN (?, ?)""", (self.workspace_id, *pair)).fetchone():
                    raise DashboardItemNotFound
                if self.store.execute(db, f"""WITH RECURSIVE upstream(item_id) AS (
                    SELECT waits_for_id FROM {self.dependencies} WHERE workspace_id = ? AND blocker_id = ?
                    UNION
                    SELECT d.waits_for_id FROM {self.dependencies} d JOIN upstream u ON d.blocker_id = u.item_id
                    WHERE d.workspace_id = ?
                ) SELECT 1 FROM upstream WHERE item_id = ?""",
                                      (self.workspace_id, pair[1], self.workspace_id, pair[0])).fetchone():
                    raise DependencyCycle("That link would create a dependency cycle.")
                self.store.execute(db, f"""INSERT INTO {self.dependencies} (workspace_id, blocker_id, waits_for_id)
                    VALUES (?, ?, ?) ON CONFLICT (workspace_id, blocker_id, waits_for_id) DO NOTHING""",
                                   (self.workspace_id, *pair))
            else:
                if pair[0] in items:
                    self.store.room(db, items[pair[0]]["room_id"]).lock()
                self.store.execute(db, f"""DELETE FROM {self.dependencies}
                    WHERE workspace_id = ? AND blocker_id = ? AND waits_for_id = ?""", (self.workspace_id, *pair))
