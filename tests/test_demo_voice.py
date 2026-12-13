import json
import tempfile
import unittest
import wave
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from pathlib import Path
from time import monotonic, sleep
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from sabha.demo import create_demo_app
from sabha.demo_answers import UNKNOWN_ANSWER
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
        self.select = lambda context: [{"id": "REL-218", "field": "status"}]
        self.note_titles = iter(())

    def model(self):
        return self

    def reply(self, messages, tools):
        if tools:
            if messages[-1]["role"] == "tool":
                return {"content": ""}
            return {"tool_calls": [{"id": "save", "function": {"name": "save_meeting_note",
                    "arguments": json.dumps({"kind": "blocker", "body": next(self.note_titles)})}}]}
        context = json.loads(messages[-1]["content"])
        self.captured.append(context)
        return {"content": json.dumps({"selections": self.select(context)})}

    def transcribe(self, path):
        self.assertEqual(path.read_bytes(), demo_wav())
        return "What is holding up Checkout?"

    def speak(self, answer):
        self.speech_inputs.append(answer)
        return BytesIO(b"fixture audio")

    def client(self, enabled):
        return TestClient(create_demo_app(self.store, poll_seconds=0.02, voice_enabled=enabled, model=self.model,
                                          transcribe=self.transcribe, speech=self.speak, score_turn=bool))

    def test_live_demo_state_changes_voice_answer_and_keeps_audio_scoped(self):
        with self.client(True) as client:
            self.assertEqual(client.get("/api/demo/voice").json(), {"available": True})
            route = "/api/demos/" + client.post("/api/demos").json()["id"]
            state = client.get(route).json()
            headers = {"Content-Type": "audio/wav"}
            probe = client.post(route + "/voice/end-of-turn", content=demo_wav(), headers=headers)
            self.assertEqual(probe.json(), {"complete": True})
            self.assertIn("smart_turn;dur=", probe.headers["Server-Timing"])
            result = client.post(route + "/voice", content=demo_wav(), headers=headers)
            self.assertEqual(result.status_code, 200, result.text)
            self.assertIn("transcribe;dur=", result.headers["Server-Timing"])
            self.assertIn("select_facts;dur=", result.headers["Server-Timing"])
            initial = result.json()
            self.assertEqual(initial["transcript"], "What is holding up Checkout?")
            self.assertEqual(initial["answer"], "Checkout rollout is blocked, waiting on Staging access.")
            self.assertEqual([item["quote"] for item in initial["sources"][1:]],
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
            self.assertIn("tts_headers;dur=", tts.headers["Server-Timing"])
            self.assertEqual(tts.content, b"fixture audio")
            self.assertEqual(self.speech_inputs, [updated["answer"]])
            self.assertEqual([item["question"] for item in self.captured],
                             [initial["transcript"], updated["transcript"]])

    def test_keyless_demo_and_voice_validation(self):
        with self.client(False) as client:
            self.assertEqual(client.get("/api/demo/voice").json(), {
                "available": False, "detail": "Chat and voice are disabled for this demo.",
            })
            route = "/api/demos/" + client.post("/api/demos").json()["id"]
            self.assertEqual(client.post(route + "/ask", json={"text": "How is Checkout?"}).status_code, 503)
            self.assertEqual(len(client.get(route).json()["tasks"]), 2)
        with self.client(True) as client:
            self.assertEqual(client.post(route + "/voice", content=demo_wav()).status_code, 415)
            result = client.post(route + "/voice", content=demo_wav(8000), headers={"Content-Type": "audio/wav"})
            self.assertEqual(result.status_code, 422)
            self.assertEqual(self.captured, [])
            self.select = lambda context: [{"id": str(uuid4()), "field": "status"}]
            answer = client.post(route + "/ask", json={"text": "How is Checkout?"})
            self.assertEqual(answer.status_code, 200)
            self.assertEqual(answer.json()["answer"], UNKNOWN_ANSWER)
            self.assertEqual(answer.json()["sources"], [])
            self.assertEqual(self.speech_inputs, [])

    def test_default_voice_config_requires_sarvam_instead_of_falling_back(self):
        with patch.dict("os.environ", {"OPENAI_API_KEY": "unused-fixture", "SABHA_DEMO_VOICE": "1"}, clear=True), \
                TestClient(create_demo_app(self.store)) as client:
            detail = "Set SARVAM_API_KEY in the server environment, then restart Sabha AI."
            self.assertEqual(client.get("/api/demo/voice").json(), {"available": False, "detail": detail})
            base = "/api/demos/" + client.post("/api/demos").json()["id"]
            settings = client.get(base + "/workspace").json()["settings"]
            for name in ("agent_provider", "transcription_provider", "speech_provider"):
                self.assertEqual(settings[name], "sarvam")
            result = client.post(base + "/ask", json={"text": "How is Checkout?"})
            self.assertEqual((result.status_code, result.json()), (503, {"detail": detail}))

    def test_reporting_lines_and_tickets_are_persisted_and_scoped_to_each_run(self):
        self.select = lambda context: [
            {"id": "SUP-19", "field": "owner"}, {"id": "SUP-19", "field": "reporting_chain"},
        ]
        with self.client(True) as client:
            run_id = client.post("/api/demos").json()["id"]
            other_id = client.post("/api/demos").json()["id"]
            base = f"/api/demos/{run_id}"
            people = base + "/workspace/people"
            first = client.post(base + "/ask", json={"text": "Who owns the support handoff, and who manages them?"}).json()
            self.assertEqual(first["answer"],
                             "Lee owns Support handoff. Lee’s reporting chain is Priya, then Maya.")
            self.assertEqual([source["id"] for source in first["sources"]],
                             ["SUP-19", "person:lee", "person:priya", "person:maya"])
            self.assertTrue(first["sources"][1]["url"].endswith("person=person%3Alee#people"))
            self.assertEqual(client.put(people + "/person:maya/manager", json={"manager_id": "person:lee"}).status_code, 409)
            self.assertEqual(client.put(people + "/person:lee/manager", json={"manager_id": "person:unknown"}).status_code, 404)
            self.assertEqual(client.put(people + "/person:lee/manager", json={"manager_id": "person:maya"}).status_code, 204)
            with self.store.connect() as db:
                self.store.execute(db, f"UPDATE {self.store.table('demo_tickets')} SET description = ? "
                                   "WHERE workspace_id = ? AND key = ?", ("Checklist is ready for review.", run_id, "SUP-19"))

        self.store = RoomStore(self.store.sqlite_path)
        with self.client(True) as client:
            reply = client.post(base + "/ask", json={"text": "What is the escalation chain for the support handoff?"}).json()
            self.assertEqual(reply["answer"], "Lee owns Support handoff. Lee’s reporting chain is Maya.")
            tickets = client.get(base + "/workspace/tickets").json()
            handoff = next(ticket for ticket in tickets if ticket["key"] == "SUP-19")
            self.assertEqual(handoff["description"], "Checklist is ready for review.")
            other = client.get(f"/api/demos/{other_id}/workspace/people").json()
            self.assertEqual(next(person for person in other if person["id"] == "person:lee")["manager_id"], "person:priya")

    def test_existing_demo_is_backfilled_without_resetting_its_blockers(self):
        with self.client(False) as client:
            run_id = client.post("/api/demos").json()["id"]
            base = f"/api/demos/{run_id}"
            access = next(item for item in client.get(base).json()["approvals"] if item["title"] == "Staging access")
            self.assertEqual(client.put(base + f"/approvals/{access['id']}").status_code, 204)
            with self.store.connect() as db:
                self.store.execute(db, f"DELETE FROM {self.store.table('demo_record_workspaces')} WHERE workspace_id = ?", (run_id,))
            state = client.get(base).json()
            checkout = next(ticket for ticket in state["tickets"] if ticket["key"] == "REL-218")
            self.assertEqual(checkout["status"], "Ready to verify")
            self.assertEqual(len(state["people"]), 4)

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
            self.assertIn("Checkout rollout is ready to verify", answer.json()["answer"])
            context = self.captured[-1]["demo_state"]
            self.assertTrue(any("900 to 230" in item["quote"] for item in context["updates"]))
            self.assertEqual(len(context["tickets"]), 6)

    def test_compare_two_tickets_and_recheck_markers_after_the_model_returns(self):
        with self.client(True) as client:
            base = "/api/demos/" + client.post("/api/demos").json()["id"]
            state = client.get(base).json()
            dashboard = base + "/workspace/dashboard/items/"
            access = next(item for item in state["approvals"] if item["title"] == "Staging access")
            checkout = next(item for item in state["tasks"] if item["title"] == "Checkout rollout")
            self.assertEqual(client.put(dashboard + checkout["id"], json={"marked": True}).status_code, 409)
            self.assertEqual(client.put(dashboard + access["id"], json={"marked": True}).status_code, 204)

            def choose(context):
                self.assertEqual(context["demo_state"]["tasks"][0]["status"], "ready_to_recheck")
                self.assertEqual(client.put(dashboard + access["id"], json={"marked": False}).status_code, 204)
                return [{"id": "REL-218", "field": "outcome"}, {"id": "PAY-104", "field": "status"}]

            self.select = choose
            reply = client.post(base + "/ask", json={"text": "Did Checkout ship, and can Payments move?"}).json()
            self.assertIn("Checkout rollout is blocked, waiting on Staging access", reply["answer"])
            self.assertIn("The outcome is still unconfirmed", reply["answer"])
            self.assertIn("Payments smoke test is blocked, waiting on Security sign-off", reply["answer"])
            self.assertEqual({item["key"] for item in reply["sources"] if "key" in item}, {"REL-218", "PAY-104"})
            self.assertEqual({item["title"] for item in reply["sources"] if "key" not in item},
                             {"Checkout rollout", "Payments smoke test", "Staging access", "Security sign-off"})

    def test_legacy_or_malformed_model_output_cannot_assert_a_completion(self):
        with self.client(True) as client:
            base = "/api/demos/" + client.post("/api/demos").json()["id"]
            for output in ('{"answer":"Checkout shipped","status_task_id":null}',
                           '{"selections":[{"id":"REL-218","field":"status"}],"answer":"Checkout shipped"}',
                           '{"selections":[{"id":"REL-218","field":"shipped"}]}', "invalid JSON"):
                with self.subTest(output=output), patch.object(self, "reply", return_value={"content": output}):
                    result = client.post(base + "/ask", json={"text": "Has Checkout shipped?"})
                    self.assertEqual(result.status_code, 200)
                    self.assertEqual(result.json()["answer"], UNKNOWN_ANSWER)
                    self.assertEqual(result.json()["sources"], [])

    def test_new_meeting_blockers_reach_dashboard_followup_and_questions(self):
        self.note_titles = iter(["Receipt export rollout", "Receipt sandbox credentials"])
        with self.client(True) as client:
            demo_id = client.post("/api/demos").json()["id"]
            base = f"/api/demos/{demo_id}"
            workspace = base + "/workspace"
            room_id = client.get(workspace).json()["room_id"]
            room = f"/api/rooms/{room_id}"
            scope = {"demoRun": demo_id}
            participants = client.get(room, params=scope).json()["participants"]
            self.assertEqual(client.post(room + "/start", params=scope, json={
                "mode": "transcribe", "present_ids": [p["id"] for p in participants],
            }).status_code, 200)
            events = [str(uuid4()), str(uuid4())]
            texts = ["I can’t release the receipt export until I have sandbox credentials.",
                     "The sandbox credentials are still waiting for Security approval."]
            for event, text, participant in zip(events, texts, participants):
                response = client.post(room + "/messages", params=scope, json={
                    "event_id": event, "text": text, "participant_id": participant["id"],
                })
                self.assertEqual(response.status_code, 200, response.text)
                self.assertTrue(all(message["source"] == "chat" for message in response.json()["messages"]))
            blockers = {item["event_id"]: item["id"] for item in client.get(workspace + "/dashboard").json()["blockers"]}
            rollout, prerequisite = [blockers[event] for event in events]
            edges = workspace + "/dashboard/dependencies/"
            self.assertEqual(client.put(edges + f"{rollout}/{prerequisite}", json={"linked": True}).status_code, 204)
            self.assertEqual(client.put(edges + f"{prerequisite}/{rollout}", json={"linked": True}).status_code, 409)
            other = client.post("/api/demos").json()["id"]
            self.assertEqual(client.put(f"/api/demos/{other}/workspace/dashboard/dependencies/{rollout}/{prerequisite}",
                                        json={"linked": True}).status_code, 404)
            self.select = lambda context: [{"id": rollout, "field": "status"}]
            self.assertIn("waiting on Receipt sandbox credentials", client.post(base + "/ask", json={
                "text": "What's blocking the receipt export?",
            }).json()["answer"])
            marker = workspace + f"/dashboard/items/{prerequisite}"
            for _ in range(2):
                self.assertEqual(client.put(marker, json={"marked": True}).status_code, 204)
            record_url = workspace + f"/meetings/{room_id}"
            until = monotonic() + 2
            while not (followups := client.get(record_url).json()["followups"]) and monotonic() < until:
                sleep(0.02)
            (delivery,) = followups
            self.assertEqual((delivery["event_id"], delivery["evidence"]), (events[0], texts[0]))
            self.assertEqual([(item["event_id"], item["evidence"]) for item in delivery["dependencies"]],
                             [(events[1], texts[1])])
            reply = client.post(base + "/ask", json={"text": "Can we retry receipt export?"}).json()
            self.assertIn("The blocker “Receipt export rollout” is ready to verify", reply["answer"])
            self.assertEqual([item["event_id"] for item in reply["sources"]], events)
            self.assertEqual(client.put(marker, json={"marked": False}).status_code, 204)
            self.assertEqual(client.put(marker, json={"marked": True}).status_code, 204)
            self.assertEqual(client.get(record_url).json()["followups"], [delivery])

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
