"""Verify one demo run, and one day, can only cause a bounded amount of model and speech work."""

import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from sabha.demo import create_demo_app
from sabha.demo_budget import configured_run_limit
from sabha.storage.rooms import RoomStore


class Model:
    """Sabha opens with one line and is silent after that; teammates always have something short to say."""

    def __init__(self):
        self.spoken = False

    def reply(self, messages, tools):
        if not messages[0]["content"].startswith("You are Sabha AI"):
            return {"content": "Nothing new from me."}
        if self.spoken:
            return {"content": "[silent]"}
        self.spoken = True
        return {"content": "Welcome, everyone."}


class DemoBudgetTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.store = RoomStore(Path(directory.name) / "demo.sqlite3")

    def client(self, enabled=True):
        model = Model()
        return TestClient(create_demo_app(self.store, poll_seconds=0.02, voice_enabled=enabled,
                                          model=lambda: model, transcribe=lambda path: "A quick note.",
                                          speech=lambda text: BytesIO(b"audio"), score_turn=bool))

    def join(self, client):
        run = client.post("/api/demos").json()["id"]
        joined = client.post(f"/api/demos/{run}/join", json={"name": "Alex"}).json()
        return run, joined["room_id"], joined["participant_id"]

    def start(self, client, run, room_id):
        room = client.get(f"/api/rooms/{room_id}", params={"demoRun": run}).json()
        return client.post(f"/api/rooms/{room_id}/start", params={"demoRun": run}, json={
            "mode": "facilitator", "present_ids": [person["id"] for person in room["participants"]]})

    def say(self, client, run, room_id, person):
        return client.post(f"/api/rooms/{room_id}/messages", params={"demoRun": run}, json={
            "participant_id": person, "event_id": str(uuid4()), "text": "Hello there."})

    def units(self, run):
        with self.store.connect() as db:
            row = self.store.execute(db, f"SELECT units FROM {self.store.table('demo_run_units')} "
                                         "WHERE workspace_id = ?", (run,)).fetchone()
        return row[0] if row else 0

    def test_each_room_event_costs_its_units(self):
        with self.client() as client:
            run, room_id, alex = self.join(client)
            self.assertEqual(self.units(run), 0)
            started = self.start(client, run, room_id)
            self.assertEqual((started.status_code, self.units(run)), (200, 1))
            self.start(client, run, room_id)                       # starting again does no work and costs nothing
            self.assertEqual(self.units(run), 1)
            self.assertEqual(self.say(client, run, room_id, alex).status_code, 200)
            self.assertEqual(self.units(run), 2)
            people = started.json()["participants"]
            maya = next(person["id"] for person in people if person["name"] == "Maya")
            turn = client.post(f"/api/rooms/{room_id}/teammates/{maya}/turn", params={"demoRun": run},
                               json={"event_id": str(uuid4())})
            self.assertEqual((turn.status_code, self.units(run)), (200, 3))
            audio = client.post(f"/api/rooms/{room_id}/audio", params={"demoRun": run, "participant_id": alex,
                                                                       "event_id": str(uuid4())},
                                content=b"recording", headers={"content-type": "audio/webm;codecs=opus"})
            self.assertEqual((audio.status_code, self.units(run)), (200, 5))
            welcome = next(m for m in started.json()["messages"] if m["source"] == "agent")
            speech = client.get(f"/api/rooms/{room_id}/messages/{welcome['id']}/speech", params={"demoRun": run})
            self.assertEqual((speech.status_code, self.units(run)), (200, 6))

    def test_run_cap_stops_the_room_but_not_the_dashboard(self):
        with patch.dict("os.environ", {"SABHA_DEMO_RUN_UNIT_LIMIT": "2"}), self.client() as client:
            run, room_id, alex = self.join(client)
            self.assertEqual(self.start(client, run, room_id).status_code, 200)
            self.assertEqual(self.say(client, run, room_id, alex).status_code, 200)
            blocked = self.say(client, run, room_id, alex)
            self.assertEqual(blocked.status_code, 429)
            self.assertIn("dashboard", blocked.json()["detail"].lower())
            self.assertEqual(client.get(f"/api/demos/{run}/workspace/dashboard").status_code, 200)
            self.assertEqual(client.get(f"/api/demos/{run}").status_code, 200)
            self.assertEqual(client.get(f"/api/rooms/{room_id}", params={"demoRun": run}).status_code, 200)
        with patch.dict("os.environ", {"SABHA_DEMO_RUN_UNIT_LIMIT": "2"}), self.client() as restarted:
            self.assertEqual(self.say(restarted, run, room_id, alex).status_code, 429)   # the count survives restarts

    def test_a_rejected_event_leaves_the_count_unchanged(self):
        with patch.dict("os.environ", {"SABHA_DEMO_RUN_UNIT_LIMIT": "2"}), self.client() as client:
            run, room_id, alex = self.join(client)
            self.start(client, run, room_id)
            audio = client.post(f"/api/rooms/{room_id}/audio", params={"demoRun": run, "participant_id": alex,
                                                                       "event_id": str(uuid4())},
                                content=b"recording", headers={"content-type": "audio/webm;codecs=opus"})
            self.assertEqual(audio.status_code, 429)            # needs 2 units, only 1 left
            self.assertEqual(self.units(run), 1)
            self.assertEqual(self.say(client, run, room_id, alex).status_code, 200)

    def test_daily_and_run_caps_both_apply(self):
        with patch.dict("os.environ", {"SABHA_DEMO_VOICE_DAILY_LIMIT": "3"}), self.client() as client:
            first, room_one, alex = self.join(client)
            self.start(client, first, room_one)
            self.say(client, first, room_one, alex)
            self.say(client, first, room_one, alex)
            second, room_two, sam = self.join(client)
            blocked = self.start(client, second, room_two)
            self.assertEqual(blocked.status_code, 429)
            self.assertIn("today", blocked.json()["detail"])
            self.assertEqual(self.units(second), 0)             # the failed daily reservation rolled the run count back

    def test_invalid_run_limit_is_rejected_at_startup(self):
        self.assertEqual(configured_run_limit({}), 80)
        self.assertEqual(configured_run_limit({"SABHA_DEMO_RUN_UNIT_LIMIT": "12"}), 12)
        for bad in ("0", "-5", "lots", ""):
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, "SABHA_DEMO_RUN_UNIT_LIMIT"):
                configured_run_limit({"SABHA_DEMO_RUN_UNIT_LIMIT": bad})
            with self.subTest(app=bad), patch.dict("os.environ", {"SABHA_DEMO_RUN_UNIT_LIMIT": bad}), \
                    self.assertRaisesRegex(ValueError, "SABHA_DEMO_RUN_UNIT_LIMIT"):
                self.client()

    def test_a_demo_without_voice_explains_why_the_room_is_off(self):
        with self.client(enabled=False) as client:
            run = client.post("/api/demos").json()["id"]
            joined = client.post(f"/api/demos/{run}/join", json={"name": "Alex"}).json()
            start = self.start(client, run, joined["room_id"])
            self.assertEqual(start.status_code, 503)
            self.assertIn("disabled", start.json()["detail"])


if __name__ == "__main__":
    unittest.main()
