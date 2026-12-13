import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from sabha.followups import publish_dependency_followups
from sabha.storage.dashboard import DashboardItemNotFound, WorkspaceDashboard, dashboard_item_id
from sabha.storage.rooms import RoomStore


class DependencyFollowupTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.store = RoomStore(Path(directory.name) / "rooms.sqlite3")
        self.store.initialize()
        self.workspace = str(uuid4())
        self.dashboard = WorkspaceDashboard(self.store, self.workspace)

    def blocker(self, text, workspace=None):
        room_id = self.store.create(workspace_id=workspace or self.workspace, title="Fixture launch")
        event_id = str(uuid4())
        transcript = f"We can't proceed with {text} yet."
        with self.store.turn(room_id) as room:
            participant = room.details()[0][0]
            room.append(event_id, participant["id"], participant["name"], "chat", transcript)
            note_id = room.add_note(event_id, "blocker", text)
        return room_id, event_id, dashboard_item_id(room_id, note_id), transcript

    def publish(self):
        return publish_dependency_followups(self.store, datetime.now(timezone.utc))

    def followups(self, room_id):
        with self.store.connect() as db:
            return self.store.room(db, room_id).snapshot()["followups"]

    def test_only_all_dependencies_resolved_can_publish_with_provenance(self):
        downstream = self.blocker("checkout rollout")
        access = self.blocker("staging credentials")
        approval = self.blocker("deployment signoff")
        unrelated = self.blocker("payments rollout")
        for upstream in (access, approval):
            self.dashboard.set_dependency(downstream[2], upstream[2], True)
        self.dashboard.set_dependency(unrelated[2], approval[2], True)

        self.assertEqual(self.publish(), 0)
        self.dashboard.mark(approval[2], True)
        self.assertEqual(self.publish(), 1)
        self.assertEqual(self.followups(downstream[0]), [])
        self.assertEqual(len(self.followups(unrelated[0])), 1)

        self.dashboard.mark(access[2], True)
        with ThreadPoolExecutor(max_workers=4) as workers:
            self.assertEqual(sum(workers.map(lambda _: self.publish(), range(8))), 1)

        self.store = RoomStore(self.store.sqlite_path)
        self.store.initialize()
        self.assertEqual(self.publish(), 0)
        followups = self.followups(downstream[0])
        self.assertEqual(len(followups), 1)
        (delivery,) = followups
        self.assertEqual(delivery["kind"], "dependencies_resolved")
        self.assertEqual(delivery["event_id"], downstream[1])
        self.assertEqual(delivery["evidence"], downstream[3])
        self.assertIn("checkout rollout", delivery["body"])
        self.assertEqual({(item["room_id"], item["event_id"], item["evidence"]) for item in delivery["dependencies"]},
                         {(record[0], record[1], record[3]) for record in (access, approval)})
        self.assertEqual({item["id"] for item in self.dashboard.read()["blockers"]},
                         {unrelated[2], downstream[2]})

    def test_resolved_downstream_and_reopened_dependency_stay_quiet(self):
        downstream = self.blocker("checkout rollout")
        other = self.blocker("guest checkout")
        dependency = self.blocker("staging credentials")
        self.dashboard.set_dependency(downstream[2], dependency[2], True)
        self.dashboard.set_dependency(other[2], dependency[2], True)
        self.dashboard.mark(dependency[2], True)
        self.dashboard.mark(downstream[2], True)
        self.dashboard.mark(dependency[2], False)
        self.assertEqual(self.publish(), 0)
        self.dashboard.mark(dependency[2], True)
        self.assertEqual(self.publish(), 1)
        self.assertEqual(self.followups(downstream[0]), [])
        self.assertEqual(len(self.followups(other[0])), 1)

    def test_cross_workspace_dependency_cannot_publish(self):
        downstream = self.blocker("checkout rollout")
        other_workspace = str(uuid4())
        dependency = self.blocker("staging credentials", workspace=other_workspace)
        with self.assertRaises(DashboardItemNotFound):
            self.dashboard.set_dependency(downstream[2], dependency[2], True)
        WorkspaceDashboard(self.store, other_workspace).mark(dependency[2], True)
        with self.store.connect() as db:
            # Invalid imported graph edges must not link evidence across workspaces.
            db.execute("INSERT INTO blocker_dependencies VALUES (?, ?, ?)", (self.workspace, downstream[2], dependency[2]))
            db.execute("INSERT INTO dashboard_item_state VALUES (?, ?, ?)",
                       (self.workspace, dependency[2], datetime.now(timezone.utc).isoformat()))
        self.assertEqual(self.publish(), 0)
        self.assertEqual(self.followups(downstream[0]), [])
