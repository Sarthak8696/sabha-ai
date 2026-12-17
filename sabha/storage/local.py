"""SQLite adapters for local product state and agent context."""

import json
import sqlite3
from contextlib import closing


class ProductStore:
    def __init__(self, path):
        self.path = path
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS standups (session TEXT PRIMARY KEY, state TEXT)")

    def change_standup(self, session, change):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT state FROM standups WHERE session = ?", (session,)).fetchone()
            state, result = change(json.loads(row[0]) if row else None)
            if state is not None:
                db.execute("INSERT INTO standups VALUES (?, ?) ON CONFLICT(session) "
                           "DO UPDATE SET state = excluded.state", (session, json.dumps(state)))
            return result

    def open_blocker_titles(self):
        return []


class AgentMemory:
    """Raw archive, recent turns, compacted batches, rollup, and pinned facts."""

    def __init__(self, path, summarize, recent=8, batch=8, max_batches=4):
        if min(recent, batch, max_batches) < 1:
            raise ValueError("Memory thresholds must be positive")
        self.path = path
        self.summarize = summarize
        self.recent = recent
        self.batch = batch
        self.max_batches = max_batches
        with closing(sqlite3.connect(path)) as db, db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS turns
                    (id INTEGER PRIMARY KEY, session TEXT, text TEXT);
                CREATE INDEX IF NOT EXISTS turns_session ON turns(session, id);
                CREATE TABLE IF NOT EXISTS batches
                    (session TEXT, through_id INTEGER, summary TEXT, PRIMARY KEY(session, through_id));
                CREATE TABLE IF NOT EXISTS rollups
                    (session TEXT PRIMARY KEY, through_id INTEGER, summary TEXT);
                CREATE TABLE IF NOT EXISTS facts
                    (session TEXT, key TEXT, value TEXT, PRIMARY KEY(session, key));
            """)

    def record(self, session, speaker, text, reply):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("INSERT INTO turns(session, text) VALUES (?, ?)",
                       (session, f"{speaker}: {text}\nSabha: {reply}"))

    def pin(self, session, key, value):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("INSERT INTO facts VALUES (?, ?, ?) ON CONFLICT(session, key) "
                       "DO UPDATE SET value = excluded.value", (session, key, value))

    def _read(self, db, session):
        rollup = db.execute("SELECT through_id, summary FROM rollups WHERE session = ?",
                            (session,)).fetchone() or (0, "")
        batches = db.execute("SELECT through_id, summary FROM batches WHERE session = ? "
                             "ORDER BY through_id", (session,)).fetchall()
        checkpoint = batches[-1][0] if batches else rollup[0]
        turns = db.execute("SELECT id, text FROM turns WHERE session = ? AND id > ? ORDER BY id",
                           (session, checkpoint)).fetchall()
        return rollup, batches, turns

    def context(self, session):
        with closing(sqlite3.connect(self.path)) as db:
            rollup, batches, turns = self._read(db, session)
            while len(turns) >= self.recent + self.batch:
                chunk = turns[:self.batch]
                summary = self.summarize([text for _, text in chunk])
                with db:
                    db.execute("INSERT OR IGNORE INTO batches SELECT ?, ?, ? WHERE NOT EXISTS "
                               "(SELECT 1 FROM rollups WHERE session = ? AND through_id >= ?)",
                               (session, chunk[-1][0], summary, session, chunk[-1][0]))
                rollup, batches, turns = self._read(db, session)
            if len(batches) > self.max_batches:
                old = batches[:-self.max_batches]
                entries = [text for _, text in old]
                if rollup[1]:
                    entries.insert(0, rollup[1])
                summary = self.summarize(entries)
                with db:
                    db.execute("BEGIN IMMEDIATE")
                    current, _, _ = self._read(db, session)
                    if current == rollup:
                        db.execute("INSERT OR REPLACE INTO rollups VALUES (?, ?, ?)",
                                   (session, old[-1][0], summary))
                        db.execute("DELETE FROM batches WHERE session = ? AND through_id <= ?",
                                   (session, old[-1][0]))
                rollup, batches, turns = self._read(db, session)
            facts = db.execute("SELECT key, value FROM facts WHERE session = ? ORDER BY key",
                               (session,)).fetchall()
            return "\n".join([rollup[1], *(text for _, text in batches),
                              *(text for _, text in turns),
                              *(f"Pinned {key}: {value}" for key, value in facts)])
