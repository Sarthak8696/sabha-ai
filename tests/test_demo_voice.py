import json
import tempfile
import unittest
import wave
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from sabha.demo import create_demo_app
from sabha.storage.rooms import RoomStore


def demo_wav(sample_rate=16_000):
    data = BytesIO()
    with wave.open(data, "wb") as recording:
        recording.setparams((1, 2, sample_rate, 0, "NONE", "not compressed"))
        recording.writeframes(b"\x01\x00" * 4000)
    return data.getvalue()


class DemoVoiceTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.store = RoomStore(Path(directory.name) / "demo.sqlite3")
        self.captured = []
        self.speech_inputs = []
        self.bad_source = False

    def model(self):
        return self

    def reply(self, messages, tools):
        self.assertEqual(tools, [])
        context = json.loads(messages[-1]["content"])
        self.captured.append(context)
        state = context["demo_state"]
        checkout = next(task for task in state["tasks"] if task["title"] == "Checkout rollout")
        access = next(approval for approval in state["approvals"] if approval["title"] == "Staging access")
        ready = checkout["status"] == "ready_to_recheck"
        self.assertEqual(bool(access["resolved_at"]), ready)
        self.assertEqual(checkout["waiting_for"], [] if ready else [access["id"]])
        answer = "Checkout is ready to recheck." if ready else "Checkout is waiting for staging access."
        source_ids = [str(uuid4())] if self.bad_source else [checkout["id"], access["id"]]
        result = {"answer": answer, "source_ids": source_ids}
        if context["question"] == "Can we retry the Checkout rollout?":
            result["answer"] = "The rollout has shipped."
            result["status_task_id"] = checkout["id"]
        return {"content": json.dumps(result)}

    def transcribe(self, path):
        self.assertEqual(path.read_bytes(), demo_wav())
        return "What is holding up Checkout?"

    def speak(self, answer):
        self.speech_inputs.append(answer)
        return BytesIO(b"fixture audio")

    def client(self, enabled):
        return TestClient(create_demo_app(self.store, voice_enabled=enabled, model=self.model,
                                          transcribe=self.transcribe, speech=self.speak, score_turn=bool))

    def test_live_demo_state_changes_voice_answer_and_keeps_audio_scoped(self):
        with self.client(True) as client:
            self.assertEqual(client.get("/api/demo/voice").json(), {"available": True})
            route = "/api/demos/" + client.post("/api/demos").json()["id"]
            state = client.get(route).json()
            headers = {"Content-Type": "audio/wav"}
            probe = client.post(route + "/voice/end-of-turn", content=demo_wav(), headers=headers)
            self.assertEqual(probe.json(), {"complete": True})
            result = client.post(route + "/voice", content=demo_wav(), headers=headers)
            self.assertEqual(result.status_code, 200, result.text)
            initial = result.json()
            self.assertEqual(initial["transcript"], "What is holding up Checkout?")
            self.assertEqual(initial["answer"], "Checkout is waiting for staging access.")
            self.assertEqual([item["quote"] for item in initial["sources"]],
                             [state["tasks"][0]["quote"], state["approvals"][0]["quote"]])
            self.assertEqual(client.get(route).json(), state)
            other = client.post("/api/demos").json()["id"]
            self.assertEqual(client.get(initial["speech_url"].replace(route, f"/api/demos/{other}")).status_code, 404)

            source = next(item for item in state["approvals"] if item["title"] == "Staging access")
            self.assertEqual(client.put(route + f"/approvals/{source['id']}").status_code, 204)
            result = client.post(route + "/ask", json={"text": "Can we retry the Checkout rollout?"})
            self.assertEqual(result.status_code, 200, result.text)
            updated = result.json()
            self.assertIn("Checkout rollout is ready to verify", updated["answer"])
            self.assertIn("outcome is still unconfirmed", updated["answer"])
            self.assertIn("REL-218", [item["id"] for item in updated["sources"]])
            tts = client.get(updated["speech_url"])
            self.assertEqual(tts.headers["Content-Type"], "audio/mpeg")
            self.assertEqual(tts.content, b"fixture audio")
            self.assertEqual(self.speech_inputs, [updated["answer"]])
            self.assertEqual([item["question"] for item in self.captured],
                             [initial["transcript"], updated["transcript"]])

    def test_keyless_demo_and_voice_validation(self):
        with self.client(False) as client:
            self.assertEqual(client.get("/api/demo/voice").json(), {"available": False})
            route = "/api/demos/" + client.post("/api/demos").json()["id"]
            self.assertEqual(client.post(route + "/ask", json={"text": "How is Checkout?"}).status_code, 503)
            self.assertEqual(len(client.get(route).json()["tasks"]), 2)
        with self.client(True) as client:
            self.assertEqual(client.post(route + "/voice", content=demo_wav()).status_code, 415)
            result = client.post(route + "/voice", content=demo_wav(8000), headers={"Content-Type": "audio/wav"})
            self.assertEqual(result.status_code, 422)
            self.assertEqual(self.captured, [])
            self.bad_source = True
            self.assertEqual(client.post(route + "/ask", json={"text": "How is Checkout?"}).status_code, 502)
            self.assertEqual(self.speech_inputs, [])

    def test_dashboard_and_live_room_share_the_demo_scope(self):
        with self.client(True) as client:
            self.assertIn('data-demo="true"', client.get("/").text)
            demo_id = client.post("/api/demos").json()["id"]
            other_id = client.post("/api/demos").json()["id"]
            base = f"/api/demos/{demo_id}/workspace"
            room_id = client.get(base).json()["room_id"]
            dashboard = client.get(base + "/dashboard").json()
            self.assertEqual(len(dashboard["important_notes"]), 3)
            self.assertIn("SEARCH-32", {ticket["key"] for ticket in client.get(base + "/tickets").json()})
            room = f"/api/rooms/{room_id}"
            self.assertEqual(client.get(room, params={"demoRun": other_id}).status_code, 404)
            self.assertEqual(client.get(f"/api/demos/{other_id}/workspace/meetings/{room_id}").status_code, 404)
            self.assertEqual(client.get(room, params={"demoRun": demo_id}).json()["title"], "Demo meeting room")
            access = next(item for item in dashboard["blockers"] if item["body"] == "Staging access")
            self.assertEqual(client.put(base + f"/dashboard/items/{access['id']}", json={"marked": True}).status_code, 204)
            checkout = next(ticket for ticket in client.get(base + "/tickets").json() if ticket["key"] == "REL-218")
            self.assertEqual(checkout["status"], "Ready to verify")
            answer = client.post(f"/api/demos/{demo_id}/ask", json={"text": "What changed?"})
            self.assertEqual(answer.status_code, 200, answer.text)
            self.assertEqual(answer.json()["answer"], "Checkout is ready to recheck.")
            context = self.captured[-1]["demo_state"]
            self.assertTrue(any("900 to 230" in item["quote"] for item in context["updates"]))
            self.assertEqual(len(context["tickets"]), 6)

    def test_each_run_has_a_question_budget(self):
        with patch("sabha.demo_voice.QUESTIONS_PER_RUN", 1), self.client(True) as client:
            route = "/api/demos/" + client.post("/api/demos").json()["id"]
            self.assertEqual(client.post(route + "/ask", json={"text": "How is Checkout?"}).status_code, 200)
            self.assertEqual(client.post(route + "/ask", json={"text": "How is Checkout?"}).status_code, 429)
            self.assertEqual(len(self.captured), 1)

    def test_daily_provider_budget_covers_spoken_questions_and_speech_across_restarts(self):
        with patch.dict("os.environ", {"SABHA_DEMO_VOICE_DAILY_LIMIT": "3"}):
            with self.client(True) as client:
                route = "/api/demos/" + client.post("/api/demos").json()["id"]
                answer = client.post(route + "/voice", content=demo_wav(), headers={"Content-Type": "audio/wav"})
                self.assertEqual(answer.status_code, 200, answer.text)
                speech_url = answer.json()["speech_url"]
                self.assertEqual(client.get(speech_url).status_code, 200)
            with self.client(True) as client:
                other = "/api/demos/" + client.post("/api/demos").json()["id"]
                request = client.post(other + "/ask", json={"text": "How is Checkout?"})
                self.assertEqual(request.status_code, 429)
                self.assertIn("today’s voice limit", request.json()["detail"])
                self.assertEqual(client.get(speech_url).status_code, 429)
                self.assertEqual(client.get(other).status_code, 200)
        self.assertEqual(len(self.captured), 1)
        self.assertEqual(len(self.speech_inputs), 1)

    def test_daily_provider_budget_is_shared_between_concurrent_demo_runs(self):
        with patch.dict("os.environ", {"SABHA_DEMO_VOICE_DAILY_LIMIT": "1"}), self.client(True) as client:
            paths = ["/api/demos/" + client.post("/api/demos").json()["id"] + "/ask" for _ in range(2)]

            def ask(path):
                return client.post(path, json={"text": "How is Checkout?"}).status_code

            with ThreadPoolExecutor(max_workers=2) as workers:
                self.assertEqual(sorted(workers.map(ask, paths)), [200, 429])
        self.assertEqual(len(self.captured), 1)
