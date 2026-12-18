"""Verify that starting a demo run hands back the run's standup room, so a page can open it straight away."""

import tempfile
import unittest
from io import BytesIO
from pathlib import Path

from fastapi.testclient import TestClient

from sabha.demo import create_demo_app
from sabha.storage.rooms import RoomStore


class DemoRunTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        store = RoomStore(Path(directory.name) / "demo.sqlite3")
        self.app = create_demo_app(store, poll_seconds=0.02, voice_enabled=True, model=lambda: None,
                                   transcribe=lambda path: "", speech=lambda text: BytesIO(b"audio"),
                                   score_turn=bool, realtime_enabled=False)

    def test_starting_a_run_returns_the_room_a_visitor_joins(self):
        with TestClient(self.app) as client:
            started = client.post("/api/demos")
            self.assertEqual(started.status_code, 201)
            run, room = started.json()["id"], started.json()["room_id"]
            joined = client.post(f"/api/demos/{run}/join", json={"name": "Alex"}).json()
            self.assertEqual(joined["room_id"], room)
            opened = client.get(f"/api/rooms/{room}", params={"demoRun": run}).json()
        self.assertIsNone(opened["meeting"])
        self.assertEqual(opened["messages"], [])

    def test_every_run_gets_its_own_room(self):
        with TestClient(self.app) as client:
            rooms = {client.post("/api/demos").json()["room_id"] for _ in range(3)}
        self.assertEqual(len(rooms), 3)


if __name__ == "__main__":
    unittest.main()
