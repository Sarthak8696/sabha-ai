"""Private browser chat history inside a fictional demo run."""

import json
from datetime import datetime, timezone
from uuid import uuid4


class ChatNotFound(LookupError):
    pass


class ChatLimitReached(ValueError):
    pass


class DemoChats:
    def __init__(self, store):
        self.store = store
        self.chats = store.table("demo_chats")
        self.turns = store.table("demo_chat_turns")
        self.replies = store.table("demo_voice_replies")

    def initialize(self, db):
        db.execute(f"""CREATE TABLE IF NOT EXISTS {self.chats} (
            room_id TEXT NOT NULL REFERENCES {self.store.table('rooms')}(id) ON DELETE CASCADE,
            id TEXT NOT NULL, browser_id TEXT NOT NULL, title TEXT, updated_at TEXT NOT NULL,
            PRIMARY KEY (room_id, id)
        )""")
        db.execute(f"""CREATE TABLE IF NOT EXISTS {self.turns} (
            room_id TEXT NOT NULL, chat_id TEXT NOT NULL, reply_id TEXT NOT NULL,
            position INTEGER NOT NULL, transcript TEXT NOT NULL, sources TEXT NOT NULL, topic_ids TEXT NOT NULL,
            PRIMARY KEY (room_id, chat_id, position), UNIQUE (room_id, reply_id),
            FOREIGN KEY (room_id, chat_id) REFERENCES {self.chats}(room_id, id) ON DELETE CASCADE,
            FOREIGN KEY (room_id, reply_id) REFERENCES {self.replies}(room_id, id) ON DELETE CASCADE
        )""")

    def create(self, room_id, browser_id):
        chat_id = str(uuid4())
        updated_at = datetime.now(timezone.utc).isoformat()
        with self.store.turn(room_id) as room:
            count, = room.execute(f"SELECT COUNT(*) FROM {self.chats} WHERE room_id = ? AND browser_id = ?",
                                  (room_id, browser_id)).fetchone()
            if count >= 24:
                raise ChatLimitReached
            room.execute(f"INSERT INTO {self.chats} (room_id, id, browser_id, updated_at) VALUES (?, ?, ?, ?)",
                         (room_id, chat_id, browser_id, updated_at))
        return {"id": chat_id, "title": "New chat", "updated_at": updated_at}

    def list(self, room_id, browser_id):
        with self.store.connect() as db:
            rows = self.store.execute(db, f"""SELECT id, title, updated_at FROM {self.chats}
                WHERE room_id = ? AND browser_id = ? AND title IS NOT NULL ORDER BY updated_at DESC, id""",
                                      (room_id, browser_id))
            return [{"id": chat_id, "title": title, "updated_at": updated_at} for chat_id, title, updated_at in rows]

    def read(self, room_id, browser_id, chat_id):
        with self.store.connect() as db:
            chat = self.store.execute(db, f"""SELECT title, updated_at FROM {self.chats}
                WHERE room_id = ? AND browser_id = ? AND id = ?""", (room_id, browser_id, chat_id)).fetchone()
            if chat is None:
                raise ChatNotFound
            records = self.store.execute(db, f"""SELECT t.reply_id, t.transcript, r.answer, t.sources, t.topic_ids
                FROM {self.turns} t JOIN {self.replies} r ON t.room_id = r.room_id AND t.reply_id = r.id
                WHERE t.room_id = ? AND t.chat_id = ? ORDER BY t.position""", (room_id, chat_id))
            turns = [{"reply_id": reply_id, "transcript": transcript, "answer": answer,
                      "sources": json.loads(sources), "topic_ids": json.loads(topics)}
                     for reply_id, transcript, answer, sources, topics in records]
        return {"id": chat_id, "title": chat[0] or "New chat", "updated_at": chat[1], "turns": turns}

    def append(self, room, chat_id, reply_id, transcript, sources, topics):
        position, = room.execute(f"""SELECT COALESCE(MAX(position), 0) + 1 FROM {self.turns}
            WHERE room_id = ? AND chat_id = ?""", (room.room_id, chat_id)).fetchone()
        room.execute(f"""INSERT INTO {self.turns}
            (room_id, chat_id, reply_id, position, transcript, sources, topic_ids) VALUES (?, ?, ?, ?, ?, ?, ?)""",
                     (room.room_id, chat_id, reply_id, position, transcript, json.dumps(sources, ensure_ascii=False),
                      json.dumps(topics)))
        title = " ".join(transcript.split())
        if len(title) > 72:
            title = title[:69].rstrip() + "…"
        updated_at = datetime.now(timezone.utc).isoformat()
        title, = room.execute(f"""UPDATE {self.chats} SET title = COALESCE(title, ?), updated_at = ?
            WHERE room_id = ? AND id = ? RETURNING title""", (title, updated_at, room.room_id, chat_id)).fetchone()
        return {"id": chat_id, "title": title, "updated_at": updated_at}

    def owner_of_reply(self, room, reply_id):
        row = room.execute(f"""SELECT c.browser_id FROM {self.turns} t JOIN {self.chats} c
            ON t.room_id = c.room_id AND t.chat_id = c.id WHERE t.room_id = ? AND t.reply_id = ?""",
                           (room.room_id, reply_id)).fetchone()
        return row[0] if row else None
