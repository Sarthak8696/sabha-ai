"""Room transcripts and transactional standup state for SQLite and Postgres."""

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from uuid import UUID, uuid4, uuid5

from sabha.storage.dashboard import initialize_dashboard
from sabha.storage.followups import delivered_followups, initialize_followups


class RoomNotFound(LookupError):
    pass


class RoomStore:
    def __init__(self, sqlite_path, postgres_dsn=None):
        self.sqlite_path = sqlite_path
        self.postgres_dsn = postgres_dsn

    @contextmanager
    def connect(self):
        if self.postgres_dsn:
            import psycopg

            db = psycopg.connect(self.postgres_dsn, connect_timeout=5)
        else:
            db = sqlite3.connect(self.sqlite_path, timeout=30)
            db.execute("PRAGMA foreign_keys = ON")
        try:
            with db:
                yield db
        finally:
            db.close()

    def initialize(self):
        with self.connect() as db:
            if self.postgres_dsn:
                db.execute("CREATE SCHEMA IF NOT EXISTS sabha_rooms")
            db.execute(f"""CREATE TABLE IF NOT EXISTS {self.table("rooms")} (
                id TEXT PRIMARY KEY, participants TEXT NOT NULL,
                standup_state TEXT, next_position INTEGER NOT NULL DEFAULT 1
            )""")
            db.execute(f"""CREATE TABLE IF NOT EXISTS {self.table("messages")} (
                room_id TEXT NOT NULL REFERENCES {self.table("rooms")}(id) ON DELETE CASCADE,
                id TEXT NOT NULL, position INTEGER NOT NULL,
                participant_id TEXT, speaker TEXT NOT NULL, source TEXT NOT NULL,
                body TEXT NOT NULL, created_at TEXT NOT NULL,
                PRIMARY KEY (room_id, id), UNIQUE (room_id, position)
            )""")
            db.execute(f"""CREATE TABLE IF NOT EXISTS {self.table("notes")} (
                room_id TEXT NOT NULL, id TEXT NOT NULL, event_id TEXT NOT NULL,
                kind TEXT NOT NULL, body TEXT NOT NULL, created_at TEXT NOT NULL,
                PRIMARY KEY (room_id, id),
                FOREIGN KEY (room_id, event_id) REFERENCES {self.table("messages")}(room_id, id)
                    ON DELETE CASCADE
            )""")
            db.execute(f"""CREATE TABLE IF NOT EXISTS {self.table("scratchpad")} (
                room_id TEXT NOT NULL REFERENCES {self.table("rooms")}(id) ON DELETE CASCADE,
                title TEXT NOT NULL, body TEXT NOT NULL, updated_at TEXT NOT NULL,
                PRIMARY KEY (room_id, title)
            )""")
            db.execute(f"""CREATE TABLE IF NOT EXISTS {self.table("meeting_modes")} (
                room_id TEXT PRIMARY KEY REFERENCES {self.table("rooms")}(id) ON DELETE CASCADE,
                mode TEXT NOT NULL CHECK (mode IN ('facilitator', 'transcribe')),
                present_ids TEXT NOT NULL
            )""")
            db.execute(f"""CREATE TABLE IF NOT EXISTS {self.table("workspace_meetings")} (
                room_id TEXT PRIMARY KEY REFERENCES {self.table("rooms")}(id) ON DELETE CASCADE,
                workspace_id TEXT NOT NULL, title TEXT NOT NULL, created_at TEXT NOT NULL
            )""")
            db.execute(f"""CREATE INDEX IF NOT EXISTS workspace_meetings_by_date
                ON {self.table("workspace_meetings")} (workspace_id, created_at DESC)""")
            initialize_dashboard(self, db)
            initialize_followups(self, db)

    def table(self, name):
        return f"sabha_rooms.{name}" if self.postgres_dsn else name

    def create(self, *, workspace_id=None, title=None):
        room_id = str(uuid4())
        participants = [{"id": str(uuid4()), "name": name} for name in ("Priya", "Lee")]
        with self.connect() as db:
            room = self.room(db, room_id)
            room.execute(
                f"INSERT INTO {self.table('rooms')} (id, participants) VALUES (?, ?)",
                (room_id, json.dumps(participants)),
            )
            if workspace_id is not None:
                room.execute(f"""INSERT INTO {self.table("workspace_meetings")}
                    (room_id, workspace_id, title, created_at) VALUES (?, ?, ?, ?)""",
                    (room_id, workspace_id, title, datetime.now(timezone.utc).isoformat()))
        return room_id

    def room_workspace(self, room_id):
        with self.connect() as db:
            row = self.room(db, room_id).execute(f"""
                SELECT w.workspace_id FROM {self.table("rooms")} AS r
                LEFT JOIN {self.table("workspace_meetings")} AS w ON w.room_id = r.id
                WHERE r.id = ?
                """, (room_id,)).fetchone()
            if row is None:
                raise RoomNotFound(room_id)
            return row[0]

    def workspace_meetings(self, workspace_id):
        with self.connect() as db:
            rows = self.execute(db, f"""
                SELECT w.room_id, w.title, w.created_at, m.mode, r.next_position - 1
                FROM {self.table("workspace_meetings")} AS w
                JOIN {self.table("rooms")} AS r ON r.id = w.room_id
                LEFT JOIN {self.table("meeting_modes")} AS m ON m.room_id = w.room_id
                WHERE w.workspace_id = ? ORDER BY w.created_at DESC, w.room_id
                """, (workspace_id,))
            return [{"id": room_id, "title": title, "created_at": created_at, "mode": mode, "turns": turns}
                    for room_id, title, created_at, mode, turns in rows]

    def workspace_meeting(self, workspace_id, room_id):
        with self.connect() as db:
            room = self.room(db, room_id)
            row = room.execute(f"""
                SELECT title, created_at FROM {self.table("workspace_meetings")}
                WHERE workspace_id = ? AND room_id = ?
                """, (workspace_id, room_id)).fetchone()
            if row is None:
                raise RoomNotFound(room_id)
            return {**room.snapshot(), "title": row[0], "created_at": row[1]}

    def execute(self, db, sql, params=()):
        if self.postgres_dsn:
            sql = sql.replace("?", "%s")
        return db.execute(sql, params)

    def room(self, db, room_id):
        return RoomTransaction(self, db, room_id)

    @contextmanager
    def turn(self, room_id):
        with self.connect() as db:
            room = self.room(db, room_id)
            room.lock()
            yield room


class RoomTransaction:
    def __init__(self, store, db, room_id):
        self.store = store
        self.db = db
        self.room_id = room_id
        self.rooms = store.table("rooms")
        self.messages = store.table("messages")

    def execute(self, sql, params=()):
        return self.store.execute(self.db, sql, params)

    def lock(self):
        # Serialize writes within a room, including blocker resolution and delivery.
        if self.execute(f"UPDATE {self.rooms} SET next_position = next_position "
                        "WHERE id = ?", (self.room_id,)).rowcount != 1:
            raise RoomNotFound(self.room_id)

    def details(self):
        row = self.execute(f"SELECT participants, standup_state FROM {self.rooms} WHERE id = ?",
                           (self.room_id,)).fetchone()
        if row is None:
            raise RoomNotFound(self.room_id)
        return json.loads(row[0]), json.loads(row[1]) if row[1] else None

    def history(self, limit=None):
        fields = "id, position, participant_id, speaker, source, body, created_at"
        if limit is None:
            rows = self.execute(f"SELECT {fields} FROM {self.messages} WHERE room_id = ? ORDER BY position",
                                (self.room_id,))
        else:
            rows = self.execute(
                f"SELECT {fields} FROM {self.messages} WHERE room_id = ? ORDER BY position DESC LIMIT ?",
                (self.room_id, limit),
            ).fetchall()[::-1]
        return [dict(zip(fields.split(", "), row)) for row in rows]

    def has_message(self, event_id):
        return self.execute(f"SELECT 1 FROM {self.messages} WHERE room_id = ? AND id = ?",
                            (self.room_id, event_id)).fetchone() is not None

    def last_position(self):
        return self.execute(f"SELECT next_position - 1 FROM {self.rooms} WHERE id = ?",
                            (self.room_id,)).fetchone()[0]

    def meeting_mode(self):
        row = self.execute(f"SELECT mode, present_ids FROM {self.store.table('meeting_modes')} "
                           "WHERE room_id = ?", (self.room_id,)).fetchone()
        return {"mode": row[0], "present_ids": json.loads(row[1])} if row else None

    def set_meeting_mode(self, mode, present_ids):
        self.execute(f"INSERT INTO {self.store.table('meeting_modes')} (room_id, mode, present_ids) "
                     "VALUES (?, ?, ?)", (self.room_id, mode, json.dumps(present_ids)))

    @contextmanager
    def note_transaction(self):
        self.execute("SAVEPOINT extract_notes")
        try:
            yield
        except Exception:
            self.execute("ROLLBACK TO SAVEPOINT extract_notes")
            raise
        finally:
            self.execute("RELEASE SAVEPOINT extract_notes")

    def agent_reply(self, event_id):
        row = self.execute(f"SELECT body FROM {self.messages} "
                           "WHERE room_id = ? AND id = ? AND source = 'agent'",
                           (self.room_id, event_id)).fetchone()
        return row[0] if row else None

    def append(self, event_id, participant_id, speaker, source, body):
        position = self.execute(
            f"UPDATE {self.rooms} SET next_position = next_position + 1 "
            "WHERE id = ? RETURNING next_position - 1", (self.room_id,),
        ).fetchone()[0]
        self.execute(
            f"INSERT INTO {self.messages} VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (self.room_id, event_id, position, participant_id, speaker, source, body,
             datetime.now(timezone.utc).isoformat()),
        )

    def change_standup(self, session, change):
        if session != self.room_id:
            raise ValueError("Unexpected room session")
        _, current = self.details()
        state, result = change(current)
        if state is not None:
            self.execute(f"UPDATE {self.rooms} SET standup_state = ? WHERE id = ?",
                         (json.dumps(state), self.room_id))
        return result

    def add_note(self, event_id, kind, body):
        note_id = str(uuid5(UUID(event_id), f"{kind}:{body}"))
        self.execute(f"INSERT INTO {self.store.table('notes')} "
                     "(room_id, id, event_id, kind, body, created_at) VALUES (?, ?, ?, ?, ?, ?) "
                     "ON CONFLICT (room_id, id) DO NOTHING",
                     (self.room_id, note_id, event_id, kind, body, datetime.now(timezone.utc).isoformat()))
        return note_id

    def notes(self):
        rows = self.execute(f"SELECT event_id, kind, body FROM {self.store.table('notes')} "
                            "WHERE room_id = ? ORDER BY created_at, event_id, kind, body", (self.room_id,))
        return [{"event_id": event_id, "kind": kind, "body": body} for event_id, kind, body in rows]

    def write_scratchpad(self, title, body):
        self.execute(f"INSERT INTO {self.store.table('scratchpad')} "
                     "(room_id, title, body, updated_at) VALUES (?, ?, ?, ?) "
                     "ON CONFLICT (room_id, title) DO UPDATE SET body = excluded.body, "
                     "updated_at = excluded.updated_at",
                     (self.room_id, title, body, datetime.now(timezone.utc).isoformat()))

    def read_scratchpad(self, title=None):
        table = self.store.table("scratchpad")
        if title is not None:
            row = self.execute(f"SELECT body FROM {table} WHERE room_id = ? AND title = ?",
                               (self.room_id, title)).fetchone()
            return {"title": title, "body": row[0]} if row else {"title": title, "found": False}
        rows = self.execute(f"SELECT title FROM {table} WHERE room_id = ? "
                            "ORDER BY updated_at DESC, title LIMIT 20", (self.room_id,))
        return {"titles": [row[0] for row in rows]}

    def snapshot(self):
        participants, state = self.details()
        return {"id": self.room_id, "participants": participants, "standup": state, "meeting": self.meeting_mode(),
                "messages": self.history(), "notes": self.notes(), "followups": delivered_followups(self)}
