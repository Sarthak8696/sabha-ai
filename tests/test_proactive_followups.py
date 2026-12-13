"""Exercise transcript-to-follow-up delivery with an isolated room database."""

import json
import tempfile
import unittest
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
from pathlib import Path
from time import monotonic, sleep
from urllib.error import URLError
from uuid import uuid4

try:
    from fastapi.testclient import TestClient
except ImportError:
    TestClient = None

from sabha.storage.rooms import RoomStore


BLOCKER = "The fixture rollout has to wait until the sandbox account is ready."
SUMMARY = "Fixture rollout is waiting for a sandbox account"
RESOLUTION = "The sandbox account is ready and the fixture rollout is unblocked."


class FictionalMeetingModel:
    def __init__(self):
        self.extractions = []
        self.fail_next_classification = False
        self.fail_next_extraction = False

    def reply(self, messages, tools):
        if messages[0]["content"].startswith("Identify current work blockers"):
            assert not tools, "Silent extraction should not get meeting or connector tools"
            if self.fail_next_extraction:
                self.fail_next_extraction = False
                raise URLError("fixture provider temporarily unavailable")
            payload = json.loads(messages[-1]["content"])
            utterance = payload["latest_utterance"]["body"]
            changes = {"opened": [], "resolved": []}
            if utterance == BLOCKER:
                changes["opened"] = [{"summary": SUMMARY, "evidence": BLOCKER}]
            elif utterance == RESOLUTION:
                blocker_id = next(item["id"] for item in payload["open_blockers"] if item["summary"] == SUMMARY)
                changes["resolved"] = [{"id": blocker_id, "evidence": RESOLUTION}]
            self.extractions.append(utterance)
            return {"content": json.dumps(changes)}
        if messages[0]["content"].startswith("Check whether the latest utterance confirms a completed resolution"):
            payload = json.loads(messages[-1]["content"])
            confirmed = [item["id"] for item in payload["candidates"] if item["evidence"] == RESOLUTION]
            opened = [item["id"] for item in payload["openings"] if item["evidence"] == BLOCKER]
            return {"content": json.dumps({"confirmed": confirmed, "opened": opened})}
        if messages[0]["content"].startswith("Classify the latest utterance"):
            if self.fail_next_classification:
                self.fail_next_classification = False
                raise URLError("fixture live reply unavailable")
            return {"content": "listen"}
        return {"content": ""}


@unittest.skipIf(TestClient is None, "Install the browser dependencies to verify follow-ups")
class ProactiveFollowupTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.database = Path(directory.name) / "rooms.sqlite3"
        self.store = RoomStore(self.database)
        self.model = FictionalMeetingModel()
        self.now = datetime(2026, 1, 1, tzinfo=timezone.utc)

    def client(self, **options):
        from sabha.web import create_app

        return TestClient(create_app(
            store=RoomStore(self.database), model=lambda: self.model,
            followup_delay=60, followup_poll=0.01, followup_clock=lambda: self.now, **options,
        ))

    def wait_for(self, check):
        deadline = monotonic() + 4
        while monotonic() < deadline:
            if result := check():
                return result
            sleep(0.01)
        self.fail("Timed out waiting for the follow-up worker")

    def snapshot(self, room_id):
        with self.store.connect() as db:
            return self.store.room(db, room_id).snapshot()

    def extraction_attempts(self, room_id, event_id):
        with self.store.connect() as db:
            attempts, = self.store.execute(db, f"""SELECT attempts FROM {self.store.table('followup_turns')}
                WHERE room_id = ? AND event_id = ?""", (room_id, event_id)).fetchone()
        return attempts

    def say(self, client, room, text, *, event_id=None):
        event_id = event_id or str(uuid4())
        response = client.post(f"/api/rooms/{room['id']}/messages", json={
            "participant_id": room["participants"][0]["id"], "event_id": event_id, "text": text,
        })
        self.assertEqual(response.status_code, 200, response.text)
        return event_id, response.json()

    def test_unaddressed_blocker_delivers_once_after_restart_without_a_client_request(self):
        with self.client() as client:
            room = client.post("/api/rooms").json()
            room_id = room["id"]
            event_id, state = self.say(client, room, BLOCKER)
            self.assertEqual([entry["id"] for entry in state["messages"]], [event_id])
            self.assertFalse(state["followups"])
            self.wait_for(lambda: self.snapshot(room_id)["notes"])
            self.assertEqual(self.model.extractions, [BLOCKER])

            _, state = self.say(client, room, BLOCKER, event_id=event_id)
            self.assertEqual([entry["id"] for entry in state["messages"]], [event_id])
            self.assertFalse(state["followups"])

        self.now += timedelta(seconds=61)
        with self.client() as reopened_server:
            # Start the app and wait for a durable message before making any HTTP request.
            delivered = self.wait_for(lambda: self.snapshot(room_id)["followups"])
            self.assertEqual(len(delivered), 1)
            self.assertEqual(delivered[0]["event_id"], event_id)
            self.assertEqual(delivered[0]["evidence"], BLOCKER)
            self.assertIn("sandbox account", delivered[0]["body"])
            self.assertEqual(reopened_server.get(f"/api/rooms/{room_id}").json()["followups"], delivered)

        self.now += timedelta(hours=1)
        with self.client() as restarted_again:
            _, state = self.say(restarted_again, room, BLOCKER, event_id=event_id)
            self.assertEqual(state["followups"], delivered)
            self.assertEqual(state["messages"][0]["body"], BLOCKER)
            self.assertEqual(self.model.extractions, [BLOCKER])

    def test_resolved_blocker_stays_quiet_in_transcribe_mode(self):
        with self.client() as client:
            room = client.post("/api/rooms").json()
            room_id = room["id"]
            self.assertEqual(client.post(f"/api/rooms/{room_id}/start", json={
                "mode": "transcribe", "present_ids": [room["participants"][0]["id"]],
            }).status_code, 200)
            self.say(client, room, BLOCKER)
            self.wait_for(lambda: self.snapshot(room_id)["notes"])
            self.say(client, room, RESOLUTION)
            self.wait_for(lambda: RESOLUTION in self.model.extractions)

            # A second live blocker acts as a witness that a due sweep actually ran.
            live_room = client.post("/api/rooms").json()
            self.say(client, live_room, BLOCKER)
            self.wait_for(lambda: self.snapshot(live_room["id"])["notes"])
            self.now += timedelta(seconds=61)
            self.wait_for(lambda: self.snapshot(live_room["id"])["followups"])
            state = client.get(f"/api/rooms/{room_id}").json()
            self.assertEqual([entry["body"] for entry in state["messages"]], [BLOCKER, RESOLUTION])
            self.assertFalse(state["followups"])

    def test_failed_extraction_preserves_transcript_and_can_retry(self):
        with self.client() as client:
            room = client.post("/api/rooms").json()
            room_id = room["id"]
            self.model.fail_next_extraction = True
            event_id, _ = self.say(client, room, BLOCKER)
            self.wait_for(lambda: self.extraction_attempts(room_id, event_id))
            self.assertEqual([entry["id"] for entry in self.snapshot(room_id)["messages"]], [event_id])
            self.now += timedelta(seconds=61)
            self.wait_for(lambda: self.snapshot(room_id)["notes"])
            self.assertEqual(len(self.wait_for(lambda: self.snapshot(room_id)["followups"])), 1)

    def test_live_reply_failure_cannot_rollback_the_followup_job(self):
        with self.client() as client:
            room = client.post("/api/rooms").json()
            self.model.fail_next_classification = True
            response = client.post(f"/api/rooms/{room['id']}/messages", json={
                "participant_id": room["participants"][0]["id"], "event_id": str(uuid4()), "text": BLOCKER,
            })
            self.assertEqual(response.status_code, 502)
            self.assertIn("was recorded", response.json()["detail"])
            self.assertEqual([message["body"] for message in self.snapshot(room["id"])["messages"]], [BLOCKER])
            self.wait_for(lambda: self.snapshot(room["id"])["notes"])
            self.now += timedelta(seconds=61)
            self.wait_for(lambda: self.snapshot(room["id"])["followups"])

    def test_delivered_followup_respects_workspace_room_access(self):
        from sabha.admin import ROOM_COOKIE, session_hash

        workspace = uuid4()
        token = "a" * 43

        class IsolatedControl:
            def connect(self):
                return nullcontext(None)

            def admin_account(self, _, signed, account):
                return signed == session_hash(token) and account == workspace

        with self.client(control=IsolatedControl()) as client:
            room_id = self.store.create(workspace_id=str(workspace), title="Fictional rollout")
            room_path = f"/api/rooms/{room_id}"
            client.cookies.set(ROOM_COOKIE, token)
            evidence_id, _ = self.say(client, client.get(room_path).json(), BLOCKER)
            self.wait_for(lambda: self.snapshot(room_id)["notes"])
            self.now += timedelta(seconds=61)
            self.wait_for(lambda: self.snapshot(room_id)["followups"])
            self.assertEqual(client.get(room_path).json()["followups"][0]["event_id"], evidence_id)
            self.assertEqual(client.get(room_path + "/followups").json()["followups"][0]["event_id"], evidence_id)
            client.cookies.set(ROOM_COOKIE, "b" * 43)
            self.assertEqual(client.get(room_path).status_code, 404)
            self.assertEqual(client.get(room_path + "/followups").status_code, 404)
