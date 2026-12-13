"""Publish evidence-linked updates when tracked blockers' dependencies clear."""

import json
from collections import defaultdict
from uuid import UUID, uuid5

from sabha.storage.dashboard import dashboard_item_id


def initialize_dependency_followups(store, db):
    db.execute(f"""CREATE TABLE IF NOT EXISTS {store.table('dependency_followups')} (
        workspace_id TEXT NOT NULL, blocker_id TEXT NOT NULL, room_id TEXT NOT NULL,
        note_id TEXT NOT NULL, body TEXT NOT NULL, evidence TEXT NOT NULL,
        dependencies TEXT NOT NULL, delivered_at TEXT NOT NULL,
        PRIMARY KEY (workspace_id, blocker_id),
        FOREIGN KEY (room_id, note_id) REFERENCES {store.table('notes')}(room_id, id) ON DELETE CASCADE
    )""")
    db.execute(f"""CREATE INDEX IF NOT EXISTS dependency_followups_by_room
        ON {store.table('dependency_followups')} (room_id)""")


def delivered_dependency_followups(room):
    table = room.store.table
    rows = room.execute(f"""
        SELECT f.note_id, n.event_id, f.body, f.evidence, f.delivered_at, f.dependencies
        FROM {table('dependency_followups')} f
        JOIN {table('notes')} n ON n.room_id = f.room_id AND n.id = f.note_id
        WHERE f.room_id = ?
    """, (room.room_id,))
    return [{"id": str(uuid5(UUID(note_id), "dependencies-resolved")), "kind": "dependencies_resolved",
             "event_id": event_id, "body": body, "evidence": evidence, "created_at": delivered_at,
             "dependencies": json.loads(dependencies)}
            for note_id, event_id, body, evidence, delivered_at, dependencies in rows]


def _blocker_sources(store, db, workspace_id):
    table = store.table
    rows = store.execute(db, f"""
        SELECT n.id, n.room_id, n.event_id, n.body, m.speaker, COALESCE(f.evidence, m.body)
        FROM {table('workspace_meetings')} w
        JOIN {table('notes')} n ON n.room_id = w.room_id
        JOIN {table('messages')} m ON m.room_id = n.room_id AND m.id = n.event_id
        LEFT JOIN {table('blocker_followups')} f ON f.room_id = n.room_id AND f.note_id = n.id
        WHERE w.workspace_id = ? AND n.kind = 'blocker' AND m.participant_id IS NOT NULL
    """, (workspace_id,))
    return {dashboard_item_id(room_id, note_id): {"note_id": note_id, "room_id": room_id,
            "event_id": event_id, "body": body, "speaker": speaker, "evidence": evidence}
            for note_id, room_id, event_id, body, speaker, evidence in rows}


def _candidate_edges(store, db):
    table = store.table
    return store.execute(db, f"""
        SELECT d.workspace_id, d.blocker_id, d.waits_for_id
        FROM {table('blocker_dependencies')} d
        WHERE NOT EXISTS (
            SELECT 1 FROM {table('dependency_followups')} f
            WHERE f.workspace_id = d.workspace_id AND f.blocker_id = d.blocker_id
        ) AND NOT EXISTS (
            SELECT 1 FROM {table('dashboard_item_state')} s
            WHERE s.workspace_id = d.workspace_id AND s.item_id = d.blocker_id
        ) AND NOT EXISTS (
            SELECT 1 FROM {table('blocker_dependencies')} e
            WHERE e.workspace_id = d.workspace_id AND e.blocker_id = d.blocker_id AND NOT EXISTS (
                SELECT 1 FROM {table('dashboard_item_state')} s
                WHERE s.workspace_id = e.workspace_id AND s.item_id = e.waits_for_id
            )
        )
        ORDER BY d.workspace_id, d.blocker_id, d.waits_for_id
    """).fetchall()


def _deliver(store, workspace_id, blocker_id, dependency_ids, sources, now):
    table = store.table
    target = sources[blocker_id]
    room_ids = {target["room_id"], *(sources[item_id]["room_id"] for item_id in dependency_ids)}
    with store.connect() as db:
        # Dashboard marker and edge changes lock the same rooms before writing.
        for room_id in sorted(room_ids):
            store.room(db, room_id).lock()
        if store.execute(db, f"""SELECT 1 FROM {table('dashboard_item_state')}
            WHERE workspace_id = ? AND item_id = ?""", (workspace_id, blocker_id)).fetchone():
            return 0
        current = store.execute(db, f"""
            SELECT d.waits_for_id, s.changed_at FROM {table('blocker_dependencies')} d
            LEFT JOIN {table('dashboard_item_state')} s
                ON s.workspace_id = d.workspace_id AND s.item_id = d.waits_for_id
            WHERE d.workspace_id = ? AND d.blocker_id = ? ORDER BY d.waits_for_id
        """, (workspace_id, blocker_id)).fetchall()
        if [item_id for item_id, _ in current] != dependency_ids or any(not date for _, date in current):
            return 0
        fields = ("room_id", "event_id", "body", "evidence")
        dependencies = [{"id": item_id, "resolved_at": date,
                         **{key: sources[item_id][key] for key in fields}} for item_id, date in current]
        summary = target["body"].rstrip(".!?")
        if len(dependencies) == 1:
            prerequisite = dependencies[0]["body"].rstrip(".!?")
            body = f"“{prerequisite}” was marked resolved. {target['speaker']}, can work resume on “{summary}”?"
        else:
            body = f"All tracked dependencies for “{summary}” are marked resolved. {target['speaker']}, can work resume?"
        return store.execute(db, f"""INSERT INTO {table('dependency_followups')}
            (workspace_id, blocker_id, room_id, note_id, body, evidence, dependencies, delivered_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT (workspace_id, blocker_id) DO NOTHING""",
                             (workspace_id, blocker_id, target["room_id"], target["note_id"], body,
                              target["evidence"], json.dumps(dependencies, ensure_ascii=False), now.isoformat())).rowcount


def publish_dependency_followups(store, now):
    """Deliver once per blocker when all tracked upstream sources are marked resolved."""
    candidates = defaultdict(lambda: defaultdict(list))
    with store.connect() as db:
        for workspace_id, blocker_id, waits_for_id in _candidate_edges(store, db):
            candidates[workspace_id][blocker_id].append(waits_for_id)
        sources = {workspace_id: _blocker_sources(store, db, workspace_id) for workspace_id in candidates}

    delivered = 0
    for workspace_id, blockers in candidates.items():
        workspace_sources = sources[workspace_id]
        for blocker_id, dependency_ids in blockers.items():
            if blocker_id in workspace_sources and all(item_id in workspace_sources for item_id in dependency_ids):
                delivered += _deliver(store, workspace_id, blocker_id, dependency_ids, workspace_sources, now)
    return delivered
