"""Durable work and delivery records for room-scoped blocker follow-ups."""

from datetime import timedelta

from sabha.storage.dashboard import dashboard_item_id
from sabha.storage.dependency_followups import (delivered_dependency_followups,
                                                initialize_dependency_followups)


def initialize_followups(store, db):
    table = store.table
    db.execute(f"""CREATE TABLE IF NOT EXISTS {table('followup_turns')} (
        room_id TEXT NOT NULL, event_id TEXT NOT NULL, due_at TEXT NOT NULL,
        available_at TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0, finished_at TEXT,
        PRIMARY KEY (room_id, event_id),
        FOREIGN KEY (room_id, event_id) REFERENCES {table('messages')}(room_id, id) ON DELETE CASCADE
    )""")
    db.execute(f"""CREATE TABLE IF NOT EXISTS {table('blocker_followups')} (
        room_id TEXT NOT NULL, note_id TEXT NOT NULL, evidence TEXT NOT NULL,
        due_at TEXT NOT NULL, resolved_at TEXT, delivered_at TEXT, body TEXT,
        PRIMARY KEY (room_id, note_id),
        FOREIGN KEY (room_id, note_id) REFERENCES {table('notes')}(room_id, id) ON DELETE CASCADE
    )""")
    db.execute(f"""CREATE INDEX IF NOT EXISTS followup_turns_available
        ON {table('followup_turns')} (available_at) WHERE finished_at IS NULL""")
    db.execute(f"""CREATE INDEX IF NOT EXISTS blocker_followups_due
        ON {table('blocker_followups')} (due_at) WHERE delivered_at IS NULL AND resolved_at IS NULL""")
    initialize_dependency_followups(store, db)


def delivered_followups(room):
    table = room.store.table
    rows = room.execute(f"""
        SELECT f.note_id, n.event_id, f.body, f.evidence, f.delivered_at
        FROM {table('blocker_followups')} f
        JOIN {table('notes')} n ON n.room_id = f.room_id AND n.id = f.note_id
        WHERE f.room_id = ? AND f.delivered_at IS NOT NULL
        ORDER BY f.delivered_at, f.note_id
    """, (room.room_id,))
    fields = ("id", "event_id", "body", "evidence", "created_at")
    delivered = [dict(zip(fields, row)) for row in rows] + delivered_dependency_followups(room)
    return sorted(delivered, key=lambda item: (item["created_at"], item["id"]))


class FollowupStore:
    def __init__(self, rooms):
        self.rooms = rooms
        self.turns = rooms.table("followup_turns")
        self.blockers = rooms.table("blocker_followups")
        self.notes = rooms.table("notes")
        self.messages = rooms.table("messages")
        self.workspaces = rooms.table("workspace_meetings")
        self.markers = rooms.table("dashboard_item_state")

    def enqueue(self, room, event_id, now, delay):
        room.execute(f"""INSERT INTO {self.turns} (room_id, event_id, available_at, due_at)
            VALUES (?, ?, ?, ?) ON CONFLICT (room_id, event_id) DO NOTHING""",
                     (room.room_id, event_id, now.isoformat(), (now + delay).isoformat()))

    def ready_turns(self, now):
        with self.rooms.connect() as db:
            return self.rooms.execute(db, f"""
                SELECT t.room_id, t.event_id
                FROM {self.turns} t
                JOIN {self.messages} m ON m.room_id = t.room_id AND m.id = t.event_id
                WHERE t.finished_at IS NULL AND t.available_at <= ? AND NOT EXISTS (
                    SELECT 1 FROM {self.turns} earlier
                    JOIN {self.messages} e ON e.room_id = earlier.room_id AND e.id = earlier.event_id
                    WHERE earlier.room_id = t.room_id AND earlier.finished_at IS NULL AND e.position < m.position
                )
                ORDER BY t.available_at, t.room_id LIMIT 16
            """, (now.isoformat(),)).fetchall()

    def active_blockers(self, room):
        rows = room.execute(f"""SELECT f.note_id, n.body FROM {self.blockers} f
            JOIN {self.notes} n ON n.room_id = f.room_id AND n.id = f.note_id
            WHERE f.room_id = ? AND f.resolved_at IS NULL ORDER BY f.due_at DESC LIMIT 30""", (room.room_id,))
        return [{"id": note_id, "summary": body} for note_id, body in rows
                if not self.workspace_marked(room, note_id)]

    def workspace_marked(self, room, note_id):
        return room.execute(f"""SELECT 1 FROM {self.workspaces} w JOIN {self.markers} s
            ON s.workspace_id = w.workspace_id WHERE w.room_id = ? AND s.item_id = ?""",
                            (room.room_id, dashboard_item_id(room.room_id, note_id))).fetchone() is not None

    def context(self, room_id, event_id):
        with self.rooms.connect() as db:
            room = self.rooms.room(db, room_id)
            turn = room.execute(f"""SELECT m.position, t.attempts FROM {self.turns} t
                JOIN {self.messages} m ON m.room_id = t.room_id AND m.id = t.event_id
                WHERE t.room_id = ? AND t.event_id = ? AND t.finished_at IS NULL""", (room_id, event_id)).fetchone()
            if turn is None:
                return None
            position, attempts = turn
            rows = room.execute(f"""SELECT speaker, body FROM {self.messages}
                WHERE room_id = ? AND position <= ? AND participant_id IS NOT NULL
                ORDER BY position DESC LIMIT 7""", (room_id, position)).fetchall()
            turns = [{"speaker": speaker, "body": body} for speaker, body in reversed(rows)]
            return turns[-1], turns[:-1], self.active_blockers(room), attempts

    def finish(self, room_id, event_id, changes, now):
        with self.rooms.turn(room_id) as room:
            row = room.execute(f"""UPDATE {self.turns} SET finished_at = ?
                WHERE room_id = ? AND event_id = ? AND finished_at IS NULL RETURNING due_at""",
                               (now.isoformat(), room_id, event_id)).fetchone()
            if row is None:
                return
            for note_id in changes.resolved:
                self.resolve(room, note_id, now)
            for blocker in changes.opened:
                note_id = room.add_note(event_id, "blocker", blocker.summary)
                room.execute(f"""INSERT INTO {self.blockers} (room_id, note_id, evidence, due_at)
                    VALUES (?, ?, ?, ?) ON CONFLICT (room_id, note_id) DO NOTHING""",
                             (room_id, note_id, blocker.evidence, row[0]))

    def resolve(self, room, note_id, now):
        changed = room.execute(f"""UPDATE {self.blockers} SET resolved_at = ?
            WHERE room_id = ? AND note_id = ? AND resolved_at IS NULL""",
                               (now.isoformat(), room.room_id, note_id)).rowcount
        if changed:
            room.execute(f"""INSERT INTO {self.markers} (workspace_id, item_id, changed_at)
                SELECT workspace_id, ?, ? FROM {self.workspaces} WHERE room_id = ?
                ON CONFLICT (workspace_id, item_id) DO NOTHING""",
                         (dashboard_item_id(room.room_id, note_id), now.isoformat(), room.room_id))

    def retry(self, room_id, event_id, attempts, now):
        # A concurrent worker may already have finished or retried this same extraction.
        with self.rooms.connect() as db:
            next_attempt = now + timedelta(seconds=2 ** (attempts + 2))
            self.rooms.execute(db, f"""UPDATE {self.turns} SET attempts = attempts + 1, available_at = ?, finished_at = ?
                WHERE room_id = ? AND event_id = ? AND attempts = ? AND finished_at IS NULL""",
                               (next_attempt.isoformat(), now.isoformat() if attempts >= 3 else None,
                                room_id, event_id, attempts))

    def due_blockers(self, now):
        with self.rooms.connect() as db:
            return self.rooms.execute(db, f"""
                SELECT f.room_id, f.note_id FROM {self.blockers} f
                WHERE f.due_at <= ? AND f.resolved_at IS NULL AND f.delivered_at IS NULL
                  AND NOT EXISTS (SELECT 1 FROM {self.turns} t
                      WHERE t.room_id = f.room_id AND t.finished_at IS NULL)
                ORDER BY f.due_at, f.room_id, f.note_id LIMIT 32
            """, (now.isoformat(),)).fetchall()

    def deliver(self, room_id, note_id, now):
        with self.rooms.turn(room_id) as room:
            row = room.execute(f"""
                SELECT n.body, m.speaker FROM {self.blockers} f
                JOIN {self.notes} n ON n.room_id = f.room_id AND n.id = f.note_id
                JOIN {self.messages} m ON m.room_id = n.room_id AND m.id = n.event_id
                WHERE f.room_id = ? AND f.note_id = ? AND f.delivered_at IS NULL AND f.resolved_at IS NULL
                  AND NOT EXISTS (SELECT 1 FROM {self.turns} t
                      WHERE t.room_id = f.room_id AND t.finished_at IS NULL)
            """, (room_id, note_id)).fetchone()
            if row is None:
                return
            if self.workspace_marked(room, note_id):
                self.resolve(room, note_id, now)
                return
            summary, speaker = row
            body = f"Still marked open: {summary.rstrip('.!?')}. {speaker}, is this still current?"
            room.execute(f"UPDATE {self.blockers} SET delivered_at = ?, body = ? WHERE room_id = ? AND note_id = ?",
                         (now.isoformat(), body, room_id, note_id))
