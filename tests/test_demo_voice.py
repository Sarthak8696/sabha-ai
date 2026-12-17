import json
import tempfile
import unittest
import wave
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from pathlib import Path
from threading import Event
from time import monotonic, sleep
from unittest.mock import patch
from urllib.error import HTTPError, URLError
from uuid import uuid4

from fastapi.testclient import TestClient

from sabha.demo import create_demo_app
from sabha.demo_answers import INSTRUCTIONS, UNKNOWN_ANSWER, answer_schema
from sabha.storage.rooms import RoomStore


def demo_wav(sample_rate=16_000):
    data = BytesIO()
    with wave.open(data, "wb") as recording:
        recording.setparams((1, 2, sample_rate, 0, "NONE", "not compressed"))
        recording.writeframes(b"\x01\x00" * 4000)
    return data.getvalue()


def call_tool(name, arguments, call_id=None):
    return {"tool_calls": [{"id": call_id or name, "type": "function",
                            "function": {"name": name, "arguments": json.dumps(arguments)}}]}


class DemoVoiceTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.store = RoomStore(Path(directory.name) / "demo.sqlite3")
        self.captured = []
        self.selections = {}
        self.tool_records = {}
        self.speech_inputs = []
        self.select = lambda context: [{"id": "REL-218", "field": "status"}]
        self.voice_question = "What is holding up Checkout?"
        self.note_titles = iter(())

    def model(self):
        return self

    def reply(self, messages, tools):
        if any(tool["function"]["name"] == "search_workspace" for tool in tools):
            return self.workspace_reply(messages)
        if tools:
            if messages[-1]["role"] == "tool":
                return {"content": ""}
            return {"tool_calls": [{"id": "save", "function": {"name": "save_meeting_note",
                    "arguments": json.dumps({"kind": "blocker", "body": next(self.note_titles)})}}]}
        return self.compose_reply(messages)

    def workspace_reply(self, messages):
        retrieved = [message for message in messages if message["role"] == "tool"]
        if not retrieved:
            context = json.loads(messages[1]["content"].split("\n", 1)[1])
            context["question"] = messages[-1]["content"].removeprefix("User: ")
            self.captured.append(context)
            selected = self.select(context)
            self.selections[context["question"]] = selected
            return call_tool("read_workspace_records", {"ids": [item["id"] for item in selected]},
                             call_id=json.dumps(selected))
        selected = json.loads(retrieved[0]["tool_call_id"])
        records = {item["id"]: item for message in retrieved for item in json.loads(message["content"])["records"]}
        question = messages[2]["content"].removeprefix("User: ")
        self.tool_records[question] = records
        if not records:
            return {"content": "[]"}
        if len(retrieved) == 1:
            related = []
            for item in selected:
                record = records[item["id"]]
                if item["field"] == "reporting_chain":
                    related.append(record["owner_id"])
                elif item["field"] in {"status", "outcome"}:
                    related.extend([record.get("task_id"), *(entry["id"] for entry in record.get("prerequisites", []))])
            related = list(dict.fromkeys(item for item in related if item and item not in records))
            if related:
                return call_tool("read_workspace_records", {"ids": related}, "related")
        return {"content": json.dumps(selected)}

    def compose_reply(self, messages):
        context = json.loads(messages[-1]["content"])
        records = {item["id"]: item for item in context["records"]}
        question = context["question"]
        real_records = self.tool_records[question]

        def identity(record):
            return record["category"], record.get("title", record.get("name"))

        reference_for = {identity(record): reference for reference, record in records.items()}
        selected = [{**item, "id": reference_for[identity(real_records[item["id"]])]}
                    for item in self.selections[question] if item["id"] in real_records]
        if not selected:
            return {"content": json.dumps({"kind": "no_evidence", "answer": UNKNOWN_ANSWER,
                                           "source_ids": [], "topic_ids": []})}
        parts = []
        sources = list(dict.fromkeys([*(item["id"] for item in selected),
                                     *(item for item, record in records.items() if record["category"] != "tickets")]))[:6]
        for item in selected:
            record = records[item["id"]]
            title = record["title"] if record["category"] == "tickets" else f'The blocker “{record["title"]}”'
            if item["field"] == "owner":
                parts.append(f"{record['owner']} owns {title}.")
            elif item["field"] == "reporting_chain":
                owner = next(person for person in records.values() if person.get("name") == record["owner"])
                chain = ", then ".join(person["name"] for person in owner["management_chain"])
                parts.append(f"{owner['name']}’s reporting chain is {chain}.")
            elif record["status"] == "Blocked":
                open_prerequisites = ", ".join(entry["title"] for entry in record["prerequisites"] if entry["status"] != "Marked resolved")
                parts.append(f"{title} is blocked, waiting on {open_prerequisites}.")
                if item["field"] == "outcome":
                    parts.append("The outcome is still unconfirmed.")
            else:
                parts.append(f"{title} is ready to verify. The outcome is still unconfirmed.")
        return {"content": json.dumps({"kind": "answer", "answer": " ".join(parts),
                                       "source_ids": sources, "topic_ids": [selected[0]["id"]]})}

    def transcribe(self, path):
        self.assertEqual(path.read_bytes(), demo_wav())
        return self.voice_question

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
            self.assertIn("workspace_agent;dur=", result.headers["Server-Timing"])
            initial = result.json()
            self.assertEqual(initial["transcript"], "What is holding up Checkout?")
            self.assertEqual(initial["answer"], "Checkout rollout is blocked, waiting on Staging access.")
            self.assertTrue({state["tasks"][0]["quote"], state["approvals"][0]["quote"]}.issubset(
                item.get("quote") for item in initial["sources"]
            ))
            access = self.tool_records[initial["transcript"]]["PLAT-71"]
            self.assertEqual([(task["title"], task["status"]) for task in access["dependent_work"]],
                             [("Checkout rollout", "Blocked")])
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

    def test_spoken_reply_synthesizes_first_sentence_before_model_finishes(self):
        first_audio = Event()
        first = "Checkout is waiting on staging access."
        second = "Priya owns the rollout."
        original_speech = self.speak

        def stream(messages, name, schema):
            yield '{"kind":"answer","source_ids":["REL-218"],"topic_ids":["REL-218"],"sentences":['
            yield json.dumps(first)
            self.assertTrue(first_audio.wait(5), "The first sentence should reach speech while the model is open")
            yield ',' + json.dumps(second) + ']}'

        def synthesize(sentence):
            audio = original_speech(sentence)
            if sentence == first:
                first_audio.set()
            return audio

        with patch.object(self, "speak", side_effect=synthesize), \
                patch.object(self, "stream_structured", side_effect=stream, create=True), self.client(True) as client:
            base = "/api/demos/" + client.post("/api/demos").json()["id"]
            chat = client.post(base + "/chats").json()["id"]
            reply = client.post(base + "/voice", content=demo_wav(), headers={
                "Content-Type": "audio/wav", "Accept": "application/x-ndjson", "X-Sabha-Chat": chat,
            })
            events = [json.loads(line) for line in reply.iter_lines()]
            self.assertEqual([event["type"] for event in events], ["transcript", "sentence", "audio", "sentence", "audio", "reply"])
            self.assertEqual(self.speech_inputs, [first, second])
            final = events[-1]["reply"]
            self.assertEqual(final["answer"], f"{first} {second}")
            self.assertEqual(final["sources"][0]["key"], "REL-218")
            saved = client.get(base + f"/chats/{chat}").json()["turns"]
            self.assertEqual(saved[0]["answer"], final["answer"])

    def test_spoken_reply_with_unknown_citation_keeps_claim_out_of_audio(self):
        def stream(messages, name, schema):
            yield '{"kind":"answer","source_ids":["unseen"],"topic_ids":[],"sentences":["Checkout shipped."]}'

        with patch.object(self, "stream_structured", side_effect=stream, create=True), self.client(True) as client:
            base = "/api/demos/" + client.post("/api/demos").json()["id"]
            result = client.post(base + "/voice", content=demo_wav(), headers={
                "Content-Type": "audio/wav", "Accept": "application/x-ndjson",
            })
            events = [json.loads(line) for line in result.iter_lines()]
            self.assertEqual([event["type"] for event in events], ["transcript", "reply"])
            self.assertEqual(events[-1]["reply"]["answer"], UNKNOWN_ANSWER)
            self.assertEqual(self.speech_inputs, [])

    def test_outcome_answers_read_the_record_before_responding_in_chat_or_speech(self):
        unsupported = "Checkout definitely has not shipped."
        expected = ("The outcome for Checkout rollout is still unconfirmed. "
                    "The workspace records its status as Ready to verify. "
                    "The workspace marks Staging access as resolved.")

        def attribution(messages):
            records = json.loads(messages[-1]["content"])["records"]
            blocker = next(record["id"] for record in records
                           if record["category"] == "blockers" and record["title"] == "Checkout rollout")
            # The model can propose both records for one work item and omit the linked prerequisite.
            return {"kind": "outcome", "source_ids": ["REL-218", blocker], "topic_ids": ["REL-218", blocker]}

        def compose(messages):
            return {"content": json.dumps({**attribution(messages), "answer": unsupported})}

        def stream(messages, name, schema):
            yield json.dumps({**attribution(messages), "sentences": [unsupported]})

        with patch.object(self, "compose_reply", side_effect=compose), \
                patch.object(self, "stream_structured", side_effect=stream, create=True), self.client(True) as client:
            base = "/api/demos/" + client.post("/api/demos").json()["id"]
            access = next(item for item in client.get(base).json()["approvals"] if item["title"] == "Staging access")
            self.assertEqual(client.put(base + f"/approvals/{access['id']}").status_code, 204)
            self.voice_question = "Has Checkout shipped?"
            text = client.post(base + "/ask", json={"text": self.voice_question}).json()
            self.assertEqual(text["answer"], expected)
            self.assertEqual({item["key"] for item in text["sources"]}, {"REL-218", "PLAT-71"})
            voice = client.post(base + "/voice", content=demo_wav(), headers={
                "Content-Type": "audio/wav", "Accept": "application/x-ndjson",
            })
            events = [json.loads(line) for line in voice.iter_lines()]
            self.assertEqual(events[-1]["reply"]["answer"], expected)
            self.assertEqual(" ".join(self.speech_inputs), expected)

    def test_saved_chats_keep_context_and_replies_private(self):
        with self.client(True) as client:
            base = "/api/demos/" + client.post("/api/demos").json()["id"]
            other = "/api/demos/" + client.post("/api/demos").json()["id"]
            chat = client.post(base + "/chats").json()["id"]
            headers = {"X-Sabha-Chat": chat}
            first = client.post(base + "/ask", json={"text": "What is blocking Checkout?"}, headers=headers).json()
            self.assertEqual(first["topic_ids"], ["REL-218"])

            def choose(context):
                self.assertEqual(context["previous_topic_ids"], ["REL-218"])
                self.assertEqual(context["recent_chat"][0]["question"], first["transcript"])
                return [{"id": "REL-218", "field": "owner"}]

            self.select = choose
            self.voice_question = "Who owns it?"
            typed = client.post(base + "/ask", json={"text": "Who owns it?"}, headers=headers)
            spoken = client.post(base + "/voice", content=demo_wav(), headers={**headers, "Content-Type": "audio/wav"})
            for branch in (typed, spoken):
                self.assertEqual(branch.status_code, 200, branch.text)
                self.assertEqual(branch.json()["answer"], "Priya owns Checkout rollout.")

            self.assertEqual(client.post(other + "/ask", json={"text": "Who owns it?"}, headers=headers).status_code, 404)
            new_chat = client.post(base + "/chats").json()["id"]

            def empty_context(context):
                self.assertEqual(context["recent_chat"], [])
                self.assertEqual(context["previous_topic_ids"], [])
                return [{"id": "PAY-104", "field": "status"}]

            self.select = empty_context
            client.post(base + "/ask", json={"text": "What is blocking Payments?"}, headers={"X-Sabha-Chat": new_chat})
            cookies = dict(client.cookies)

        with self.client(True) as visitor:
            self.assertEqual(visitor.get(base + "/chats").json(), [])
            self.assertEqual(visitor.get(base + f"/chats/{chat}").status_code, 404)
            self.assertEqual(visitor.get(first["speech_url"]).status_code, 404)
        with self.client(False) as returned:
            returned.cookies.update(cookies)
            saved = returned.get(base + f"/chats/{chat}").json()
            self.assertEqual([item["transcript"] for item in saved["turns"]], [first["transcript"], "Who owns it?", "Who owns it?"])
            self.assertEqual(saved["turns"][0]["sources"], first["sources"])
            self.assertEqual([item["id"] for item in returned.get(base + "/chats").json()], [new_chat, chat])

    def test_help_clarification_and_missing_evidence_have_different_replies(self):
        with self.client(True) as client:
            base = "/api/demos/" + client.post("/api/demos").json()["id"]
            for kind, expected in (("conversation", "I can help with tickets and meeting updates."),
                                   ("clarification", "Which ticket do you mean?"), ("no_evidence", UNKNOWN_ANSWER)):
                output = {"content": json.dumps({"kind": kind, "answer": expected, "source_ids": [], "topic_ids": []})}
                with self.subTest(kind=kind), patch.object(self, "reply", side_effect=[{"content": ""}, output]):
                    response = client.post(base + "/ask", json={"text": "A question"})
                self.assertEqual(response.json()["answer"], expected)
                self.assertEqual(response.json()["topic_ids"], [])

    def test_provider_http_failure_is_not_a_missing_record_reply(self):
        with self.client(True) as client:
            base = "/api/demos/" + client.post("/api/demos").json()["id"]
            failure = HTTPError("https://example.test", 503, "Unavailable", {}, None)
            with patch.object(self, "reply", side_effect=failure):
                response = client.post(base + "/ask", json={"text": "What is blocking Checkout?"})
            self.assertEqual(response.status_code, 502)
            self.assertIn("answer provider", response.json()["detail"])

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
            self.assertEqual([source["id"] for source in first["sources"]], ["SUP-19", "person:lee"])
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
            dashboard_page = client.get("/").text
            self.assertIn('data-demo="true"', dashboard_page)
            self.assertNotIn("/assets/demo-theme.css", dashboard_page)
            demo_id = client.post("/api/demos").json()["id"]
            other_id = client.post("/api/demos").json()["id"]
            base = f"/api/demos/{demo_id}/workspace"
            room_id = client.get(base).json()["room_id"]
            room_page = client.get("/", params={"room": room_id, "demoRun": demo_id}).text
            self.assertLess(room_page.index("/assets/brand.css"), room_page.index("/assets/demo-theme.css"))
            self.assertIn("/assets/demo-theme.css", client.get("/", params={"view": "intro"}).text)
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
            answer = client.post(f"/api/demos/{demo_id}/ask", json={"text": "What changed for Checkout?"})
            self.assertEqual(answer.status_code, 200, answer.text)
            self.assertIn("Checkout rollout is ready to verify", answer.json()["answer"])
            self.assertTrue(any("900 to 230" in item["body"] for item in dashboard["important_notes"]))
            self.assertEqual(len(client.get(base + "/tickets").json()), 11)

    def test_compare_two_tickets_using_markers_at_tool_execution(self):
        with self.client(True) as client:
            base = "/api/demos/" + client.post("/api/demos").json()["id"]
            state = client.get(base).json()
            dashboard = base + "/workspace/dashboard/items/"
            access = next(item for item in state["approvals"] if item["title"] == "Staging access")
            checkout = next(item for item in state["tasks"] if item["title"] == "Checkout rollout")
            self.assertEqual(client.put(dashboard + checkout["id"], json={"marked": True}).status_code, 409)
            self.assertEqual(client.put(dashboard + access["id"], json={"marked": True}).status_code, 204)

            def choose(context):
                self.assertEqual(client.get(base).json()["tasks"][0]["status"], "ready_to_recheck")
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
                           '{"kind":"answer","selections":[{"id":"REL-218","field":"status"}],"answer":"Checkout shipped"}',
                           '{"kind":"answer","selections":[{"id":"REL-218","field":"shipped"}]}', "invalid JSON"):
                with self.subTest(output=output), patch.object(self, "reply", return_value={"content": output}):
                    result = client.post(base + "/ask", json={"text": "Has Checkout shipped?"})
                    self.assertEqual(result.status_code, 200)
                    self.assertEqual(result.json()["answer"], UNKNOWN_ANSWER)
                    self.assertEqual(result.json()["sources"], [])

    def ask(self, client, base, text="hello"):
        return client.post(base + "/ask", json={"text": text})

    def test_a_message_that_is_not_about_the_records_gets_a_written_reply(self):
        greeting = "Hi, I'm Sabha AI. Ask me about a ticket, a blocker or who reports to whom."
        with self.client(True) as client:
            base = "/api/demos/" + client.post("/api/demos").json()["id"]
            self.select = lambda context: []
            output = {"kind": "conversation", "source_ids": [], "topic_ids": [], "answer": greeting}
            with patch.object(self, "compose_reply", return_value={"content": json.dumps(output)}):
                result = self.ask(client, base)
            self.assertEqual((result.json()["answer"], result.json()["sources"]), (greeting, []))
            self.assertEqual(client.get(result.json()["speech_url"]).content, b"fixture audio")

    def test_unfetched_citations_cannot_be_used(self):
        output = {"kind": "answer", "source_ids": ["unseen"], "topic_ids": ["unseen"], "answer": "Checkout shipped."}
        with self.client(True) as client:
            base = "/api/demos/" + client.post("/api/demos").json()["id"]
            with patch.object(self, "compose_reply", return_value={"content": json.dumps(output)}):
                result = self.ask(client, base, "How is Checkout?")
            self.assertEqual(result.json()["answer"], UNKNOWN_ANSWER)
            self.assertEqual(result.json()["sources"], [])

    def test_a_written_reply_about_the_records_is_never_used(self):
        claim = "There is no ticket with that name in this workspace."
        for output in ({"selections": [], "about_records": True, "reply": claim},
                       {"selections": [], "reply": claim}):
            with self.subTest(output=output), self.client(True) as client:
                base = "/api/demos/" + client.post("/api/demos").json()["id"]
                with patch.object(self, "reply", return_value={"content": json.dumps(output)}):
                    result = self.ask(client, base, "Who owns the Zorblax ticket?")
                self.assertEqual((result.json()["answer"], result.json()["sources"]), (UNKNOWN_ANSWER, []))

    def test_no_records_and_no_reply_is_the_unknown_answer(self):
        with self.client(True) as client:
            base = "/api/demos/" + client.post("/api/demos").json()["id"]
            with patch.object(self, "reply", return_value={"content": '{"selections": [], "reply": ""}'}):
                self.assertEqual(self.ask(client, base, "Who owns the Zorblax ticket?").json()["answer"], UNKNOWN_ANSWER)

    def test_workspace_reply_schema_requires_citations_and_answer(self):
        from sabha.demo_answers import WorkspaceReply
        schema = WorkspaceReply.model_json_schema()
        self.assertEqual(sorted(schema["required"]), ["answer", "kind", "source_ids", "topic_ids"])

    def test_an_unreachable_model_is_reported_not_passed_off_as_a_refusal(self):
        with self.client(True) as client:
            base = "/api/demos/" + client.post("/api/demos").json()["id"]
            with patch.object(self, "reply", side_effect=URLError("offline")):
                result = self.ask(client, base, "How is Checkout?")
            self.assertEqual(result.status_code, 502)
            self.assertIn("Couldn’t reach the answer provider", result.json()["detail"])
            self.assertEqual(self.ask(client, base, "How is Checkout?").status_code, 200)

    def test_new_meeting_blockers_reach_dashboard_followup_and_questions(self):
        self.note_titles = iter(["Receipt export rollout", "Receipt sandbox credentials"])
        with self.client(True) as client:
            demo_id = client.post("/api/demos").json()["id"]
            base = f"/api/demos/{demo_id}"
            workspace = base + "/workspace"
            room_id = client.get(workspace).json()["room_id"]
            room = f"/api/rooms/{room_id}"
            scope = {"demoRun": demo_id}
            people = [client.post(base + "/join", json={"name": name}).json()["participant_id"]
                      for name in ("Sam", "Jo")]
            participants = client.get(room, params=scope).json()["participants"]
            self.assertEqual(client.post(room + "/start", params=scope, json={
                "mode": "transcribe", "present_ids": [p["id"] for p in participants],
            }).status_code, 200)
            events = [str(uuid4()), str(uuid4())]
            texts = ["I can’t release the receipt export until I have sandbox credentials.",
                     "The sandbox credentials are still waiting for Security approval."]
            for event, text, participant in zip(events, texts, people):
                response = client.post(room + "/messages", params=scope, json={
                    "event_id": event, "text": text, "participant_id": participant,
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

    def test_a_used_up_run_says_a_fresh_run_would_help(self):
        with patch("sabha.demo_voice.QUESTIONS_PER_RUN", 1), self.client(True) as client:
            route = "/api/demos/" + client.post("/api/demos").json()["id"]
            self.assertEqual(client.post(route + "/ask", json={"text": "How is Checkout?"}).status_code, 200)
            blocked = client.post(route + "/ask", json={"text": "How is Checkout?"})
            self.assertEqual(blocked.status_code, 429)
            self.assertEqual(blocked.headers["X-Sabha-Limit"], "run")
            self.assertEqual(blocked.json()["detail"], "This demo run has used all 1 of its questions.")
            fresh = "/api/demos/" + client.post("/api/demos").json()["id"]
            self.assertEqual(client.post(fresh + "/ask", json={"text": "How is Checkout?"}).status_code, 200)

    def test_the_daily_limit_says_a_fresh_run_would_not_help(self):
        with patch.dict("os.environ", {"SABHA_DEMO_VOICE_DAILY_LIMIT": "4"}), self.client(True) as client:
            first = "/api/demos/" + client.post("/api/demos").json()["id"]   # one question uses the day's four units
            self.assertEqual(client.post(first + "/ask", json={"text": "How is Checkout?"}).status_code, 200)
            other = "/api/demos/" + client.post("/api/demos").json()["id"]
            blocked = client.post(other + "/ask", json={"text": "How is Checkout?"})
            self.assertEqual(blocked.status_code, 429)
            self.assertEqual(blocked.headers["X-Sabha-Limit"], "day")

    def test_daily_provider_budget_covers_spoken_questions_and_speech_across_restarts(self):
        with patch.dict("os.environ", {"SABHA_DEMO_VOICE_DAILY_LIMIT": "6"}):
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

            with patch.object(self, "reply", return_value={"content": ""}) as model, ThreadPoolExecutor(max_workers=2) as workers:
                self.assertEqual(sorted(workers.map(ask, paths)), [429, 429])
            self.assertEqual(model.call_count, 1)
