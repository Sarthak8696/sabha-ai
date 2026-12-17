"""Room transcripts and transactional standup state for SQLite and Postgres."""

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

from sabha.storage.dashboard import WorkspaceDashboard, initialize_dashboard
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
            db.execute(f"""CREATE TABLE IF NOT EXISTS {self.table("room_actions")} (
                room_id TEXT NOT NULL REFERENCES {self.table("rooms")}(id) ON DELETE CASCADE,
                id TEXT NOT NULL, event_id TEXT NOT NULL, tool TEXT NOT NULL, payload TEXT NOT NULL,
                created_at TEXT NOT NULL, PRIMARY KEY (room_id, id)
            )""")
            db.execute(f"""CREATE TABLE IF NOT EXISTS {self.table("room_floor")} (
                room_id TEXT PRIMARY KEY REFERENCES {self.table("rooms")}(id) ON DELETE CASCADE,
                participant_id TEXT NOT NULL, after_position INTEGER NOT NULL
            )""")
            db.execute(f"""CREATE INDEX IF NOT EXISTS workspace_meetings_by_date
                ON {self.table("workspace_meetings")} (workspace_id, created_at DESC)""")
            initialize_dashboard(self, db)
            initialize_followups(self, db)

    def table(self, name):
        return f"sabha_rooms.{name}" if self.postgres_dsn else name

    def create(self, *, workspace_id=None, title=None, participants=None):
        room_id = str(uuid4())
        if participants is None:
            participants = [{"name": name} for name in ("Priya", "Lee")]
        participants = [{"id": str(uuid4()), **person} for person in participants]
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

    def last_utterance(self):
        """The latest thing a person or a simulated teammate said, which is what a tool call on a live call is about."""
        row = self.execute(f"SELECT id, participant_id, speaker, body FROM {self.messages} "
                           "WHERE room_id = ? AND participant_id IS NOT NULL ORDER BY position DESC LIMIT 1",
                           (self.room_id,)).fetchone()
        return dict(zip(("id", "participant_id", "speaker", "body"), row)) if row else None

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

    def spoken_line(self, event_id):
        """A line Sabha AI or a simulated teammate said, which is the only kind that may be read aloud."""
        row = self.execute(f"SELECT body, source, speaker FROM {self.messages} "
                           "WHERE room_id = ? AND id = ? AND source IN ('agent', 'teammate')",
                           (self.room_id, event_id)).fetchone()
        return {"body": row[0], "source": row[1], "speaker": row[2]} if row else None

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

    def add_action(self, event_id, tool, payload):
        """Record something the agent did for a request. The same request and result are stored once."""
        action_id = str(uuid5(NAMESPACE_URL, f"{event_id}:{tool}:{payload.get('key', '')}"))
        self.execute(f"INSERT INTO {self.store.table('room_actions')} "
                     "(room_id, id, event_id, tool, payload, created_at) VALUES (?, ?, ?, ?, ?, ?) "
                     "ON CONFLICT (room_id, id) DO NOTHING",
                     (self.room_id, action_id, event_id or "", tool, json.dumps(payload),
                      datetime.now(timezone.utc).isoformat()))

    def actions(self):
        rows = self.execute(f"SELECT event_id, tool, payload, created_at FROM {self.store.table('room_actions')} "
                            "WHERE room_id = ? ORDER BY created_at, id", (self.room_id,))
        return [{"event_id": event_id, "tool": tool, "payload": json.loads(payload), "created_at": created_at}
                for event_id, tool, payload, created_at in rows]

    def workspace_id(self):
        row = self.execute(f"SELECT workspace_id FROM {self.store.table('workspace_meetings')} WHERE room_id = ?",
                           (self.room_id,)).fetchone()
        return row[0] if row else None

    def present_ids(self):
        participants, _ = self.details()
        meeting = self.meeting_mode()
        return set(meeting["present_ids"]) if meeting else {person["id"] for person in participants}

    def add_participant(self, name, kind="human", *, position=None, **fields):
        """Add someone to the room. A person who arrives after the meeting started counts as present."""
        self.lock()
        participants, _ = self.details()
        if any(person["name"].casefold() == name.casefold() for person in participants):
            raise ValueError("That name is already in this room.")
        person = {"id": str(uuid4()), "name": name, "kind": kind, **fields}
        participants.insert(len(participants) if position is None else position, person)
        self.execute(f"UPDATE {self.rooms} SET participants = ? WHERE id = ?",
                     (json.dumps(participants), self.room_id))
        if meeting := self.meeting_mode():
            self.execute(f"UPDATE {self.store.table('meeting_modes')} SET present_ids = ? WHERE room_id = ?",
                         (json.dumps([*meeting["present_ids"], person["id"]]), self.room_id))
        return person

    def set_floor(self, participant_id):
        self.execute(f"INSERT INTO {self.store.table('room_floor')} (room_id, participant_id, after_position) "
                     "VALUES (?, ?, ?) ON CONFLICT (room_id) DO UPDATE SET participant_id = excluded.participant_id, "
                     "after_position = excluded.after_position", (self.room_id, participant_id, self.last_position()))

    def floor(self):
        """Which simulated teammate is expected to speak now, and why. People are never prompted."""
        participants, standup = self.details()
        present = self.present_ids()
        teammates = [person for person in participants if person.get("kind") == "teammate" and person["id"] in present]
        if not teammates:
            return None
        asked = self.execute(f"SELECT participant_id, after_position FROM {self.store.table('room_floor')} "
                             "WHERE room_id = ?", (self.room_id,)).fetchone()
        if asked and any(person["id"] == asked[0] for person in teammates) and not self.execute(
            f"SELECT 1 FROM {self.messages} WHERE room_id = ? AND participant_id = ? AND position > ?",
            (self.room_id, asked[0], asked[1])).fetchone():
            return {"participant_id": asked[0], "reason": "asked"}
        if standup and standup["active"] and not standup.get("waiting") and standup["remaining"]:
            person = next((item for item in teammates if item["name"] == standup["remaining"][0]), None)
            latest = self.execute(f"SELECT participant_id FROM {self.messages} WHERE room_id = ? "
                                  "AND participant_id IS NOT NULL ORDER BY position DESC LIMIT 1",
                                  (self.room_id,)).fetchone()
            if person and not (latest and latest[0] == person["id"]):
                return {"participant_id": person["id"], "reason": "standup"}
        return None

    def open_blocker_titles(self):
        """Blockers still open in this room's workspace, or in this room when it belongs to none."""
        workspace_id = self.workspace_id()
        if workspace_id is None:
            return [note["body"] for note in self.notes() if note["kind"] == "blocker"]
        items = WorkspaceDashboard(self.store, workspace_id).items(self.db)
        return [item["body"] for item in items.values() if item["kind"] == "blocker" and not item["marked_at"]]

    def snapshot(self):
        participants, state = self.details()
        return {"id": self.room_id, "participants": participants, "standup": state, "meeting": self.meeting_mode(),
                "messages": self.history(), "notes": self.notes(), "followups": delivered_followups(self),
                "actions": self.actions(), "floor": self.floor()}
