"""Verify simulated teammates, joining by name, and the floor that decides who speaks next."""

import json
import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from uuid import uuid4

from fastapi.testclient import TestClient

from sabha.demo import create_demo_app
from sabha.storage.rooms import RoomStore
from sabha.teammates import persona_context


def tool_call(tool, /, **arguments):
    return {"tool_calls": [{"id": f"call-{tool}", "type": "function", "function": {
        "name": tool, "arguments": json.dumps(arguments)}}]}


class FakeModel:
    """Routes each call by its system prompt: Sabha AI, or one teammate persona by name."""

    def __init__(self, sabha=(), **people):
        self.sabha = iter(sabha)
        self.people = {name.capitalize(): iter(replies) for name, replies in people.items()}
        self.calls = []

    def reply(self, messages, tools):
        system = messages[0]["content"]
        who = "Sabha AI" if system.startswith("You are Sabha AI") else system.split(",", 1)[0][len("You are "):]
        self.calls.append({"who": who, "messages": list(messages), "tools": [t["function"]["name"] for t in tools]})
        queue = self.sabha if who == "Sabha AI" else self.people[who]
        reply = next(queue)
        if callable(reply):
            reply = reply(messages)
        return {"content": reply} if isinstance(reply, str) else reply

    def who(self):
        return [call["who"] for call in self.calls]


class TeammateTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.store = RoomStore(Path(directory.name) / "demo.sqlite3")

    def client(self, model):
        return TestClient(create_demo_app(self.store, poll_seconds=0.02, voice_enabled=True, model=lambda: model,
                                          transcribe=lambda path: "", speech=lambda text: BytesIO(b"audio"),
                                          score_turn=bool))

    def new_run(self, client, name="Alex"):
        run = client.post("/api/demos").json()["id"]
        joined = client.post(f"/api/demos/{run}/join", json={"name": name}).json()
        return run, joined["room_id"], joined["participant_id"]

    def room(self, client, run, room_id):
        return client.get(f"/api/rooms/{room_id}", params={"demoRun": run}).json()

    def start(self, client, run, room_id, present=None):
        room = self.room(client, run, room_id)
        ids = [p["id"] for p in room["participants"]] if present is None else present
        response = client.post(f"/api/rooms/{room_id}/start", params={"demoRun": run},
                               json={"mode": "facilitator", "present_ids": ids})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def teammate(self, client, run, room_id, name, event_id=None):
        room = self.room(client, run, room_id)
        person = next(p for p in room["participants"] if p["name"] == name)
        return client.post(f"/api/rooms/{room_id}/teammates/{person['id']}/turn", params={"demoRun": run},
                           json={"event_id": event_id or str(uuid4())})

    def human(self, client, run, room_id, participant_id, text):
        response = client.post(f"/api/rooms/{room_id}/messages", params={"demoRun": run}, json={
            "participant_id": participant_id, "event_id": str(uuid4()), "text": text})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def test_join_adds_one_human_after_maya_and_is_idempotent_by_name(self):
        with self.client(FakeModel()) as client:
            run, room_id, alex = self.new_run(client)
            again = client.post(f"/api/demos/{run}/join", json={"name": "  alex "}).json()
            participants = self.room(client, run, room_id)["participants"]
        self.assertEqual(again, {"room_id": room_id, "participant_id": alex})
        self.assertEqual([p["name"] for p in participants], ["Maya", "Alex", "Priya", "Lee", "Aarav"])
        self.assertEqual([p.get("kind", "human") for p in participants],
                         ["teammate", "human", "teammate", "teammate", "teammate"])

    def test_join_rejects_blank_long_unsafe_and_teammate_names(self):
        with self.client(FakeModel()) as client:
            run = client.post("/api/demos").json()["id"]
            statuses = {name: client.post(f"/api/demos/{run}/join", json={"name": name}).status_code
                        for name in ("", "   ", "x" * 41, "Al\nex", "maya", "Sabha AI", "sabha")}
        self.assertEqual(statuses, {"": 422, "   ": 422, "x" * 41: 422, "Al\nex": 422,
                                    "maya": 409, "Sabha AI": 409, "sabha": 409})

    def test_a_human_cannot_post_as_a_simulated_teammate(self):
        with self.client(FakeModel()) as client:
            run, room_id, _ = self.new_run(client)
            maya = self.room(client, run, room_id)["participants"][0]["id"]
            response = client.post(f"/api/rooms/{room_id}/messages", params={"demoRun": run}, json={
                "participant_id": maya, "event_id": str(uuid4()), "text": "I am definitely Maya."})
        self.assertEqual(response.status_code, 422)

    def test_teammate_turn_records_a_teammate_line_then_sabha_reacts(self):
        model = FakeModel(["Maya, would you like to begin?",
                           tool_call("standup_update", update="Launch review prep"), "Thanks Maya. Alex, over to you."],
                          maya=["I am preparing the go/no-go review and need the staging result."])
        with self.client(model) as client:
            run, room_id, _ = self.new_run(client)
            state = self.start(client, run, room_id)
            maya = state["participants"][0]["id"]
            self.assertEqual(state["floor"], {"participant_id": maya, "reason": "standup"})
            result = self.teammate(client, run, room_id, "Maya")
            self.assertEqual(result.status_code, 200, result.text)
            state = result.json()
        self.assertEqual([(m["source"], m["speaker"]) for m in state["messages"]],
                         [("agent", "Sabha AI"), ("teammate", "Maya"), ("agent", "Sabha AI")])
        self.assertEqual(state["messages"][1]["body"], "I am preparing the go/no-go review and need the staging result.")
        self.assertEqual(state["messages"][1]["participant_id"], maya)
        self.assertEqual(state["messages"][2]["body"], "Thanks Maya. Alex, over to you.")
        self.assertEqual(state["standup"]["remaining"][0], "Alex")
        self.assertIsNone(state["floor"])
        self.assertEqual(model.who(), ["Sabha AI", "Maya", "Sabha AI", "Sabha AI"])

    def test_teammate_turn_is_idempotent_by_event_id(self):
        model = FakeModel(["Maya first.", "[silent]"], maya=["Short update."])
        with self.client(model) as client:
            run, room_id, _ = self.new_run(client)
            self.start(client, run, room_id)
            event_id = str(uuid4())
            first = self.teammate(client, run, room_id, "Maya", event_id).json()
            calls = len(model.calls)
            again = self.teammate(client, run, room_id, "Maya", event_id).json()
        self.assertEqual(first["messages"], again["messages"])
        self.assertEqual(len(model.calls), calls)

    def test_humans_absent_and_floorless_teammates_cannot_take_a_teammate_turn(self):
        model = FakeModel(["Maya first."])
        with self.client(model) as client:
            run, room_id, alex = self.new_run(client)
            state = self.start(client, run, room_id, present=[p["id"] for p in self.room(client, run, room_id)["participants"]
                                                                if p["name"] != "Aarav"])
            ids = {p["name"]: p["id"] for p in state["participants"]}
            url = f"/api/rooms/{room_id}/teammates/%s/turn"
            body = {"event_id": str(uuid4())}
            responses = {
                "human": client.post(url % alex, params={"demoRun": run}, json=body).status_code,
                "unknown": client.post(url % uuid4(), params={"demoRun": run}, json=body).status_code,
                "absent": client.post(url % ids["Aarav"], params={"demoRun": run}, json=body).status_code,
                "not_their_turn": client.post(url % ids["Lee"], params={"demoRun": run}, json=body).status_code,
            }
        self.assertEqual(responses, {"human": 404, "unknown": 404, "absent": 404, "not_their_turn": 409})
        self.assertEqual(model.who(), ["Sabha AI"])

    def test_a_teammate_failure_posts_nothing_and_can_be_retried(self):
        from urllib.error import URLError

        class Flaky(FakeModel):
            def reply(self, messages, tools):
                if messages[0]["content"].startswith("You are Maya") and not getattr(self, "failed", False):
                    self.failed = True
                    raise URLError("provider down")
                return super().reply(messages, tools)

        model = Flaky(["Maya first.", "[silent]"], maya=["Here is my update."])
        with self.client(model) as client:
            run, room_id, _ = self.new_run(client)
            self.start(client, run, room_id)
            event_id = str(uuid4())
            failed = self.teammate(client, run, room_id, "Maya", event_id)
            self.assertEqual(failed.status_code, 502)
            self.assertEqual(len(self.room(client, run, room_id)["messages"]), 1)
            retried = self.teammate(client, run, room_id, "Maya", event_id)
        self.assertEqual(retried.status_code, 200)
        self.assertEqual(retried.json()["messages"][1]["body"], "Here is my update.")

    def test_persona_sees_only_its_own_records(self):
        model = FakeModel(["Maya first.", tool_call("standup_update", update="x"), "[silent]",
                           tool_call("standup_update", update="y"), "[silent]", "[silent]"],
                          maya=["Update one."], priya=["Update two."])
        with self.client(model) as client:
            run, room_id, alex = self.new_run(client)
            self.start(client, run, room_id)
            self.teammate(client, run, room_id, "Maya")
            self.human(client, run, room_id, alex, "I fixed the webhook.")
            self.teammate(client, run, room_id, "Priya")
        maya_prompt = next(c for c in model.calls if c["who"] == "Maya")["messages"][0]["content"]
        priya_prompt = next(c for c in model.calls if c["who"] == "Priya")["messages"][0]["content"]
        self.assertIn("REL-220", maya_prompt)
        self.assertNotIn("PAY-104", maya_prompt)
        self.assertIn("REL-218", priya_prompt)
        self.assertNotIn("REL-220", priya_prompt)
        self.assertIn("Head of Engineering", maya_prompt)

    def test_persona_context_is_limited_to_the_persons_records(self):
        run = str(uuid4())
        self.store.initialize()
        from sabha.storage.demo_records import DemoRecords
        room_id = self.store.create(workspace_id=run, title="Standup")
        DemoRecords.initialize(self.store)
        DemoRecords(self.store, run).bootstrap("2026-01-01T00:00:00+00:00")
        with self.store.turn(room_id) as room:
            context = persona_context(room, run, "person:aarav")
        self.assertEqual({t["key"] for t in context["tickets"]}, {"REL-219", "checkout-web#41"})
        self.assertEqual(context["person"]["manager"], "Priya")
        self.assertNotIn("Aarav", [p["name"] for p in context["roster"]])
        self.assertEqual({p["name"] for p in context["roster"]}, {"Maya", "Priya", "Lee"})

    def test_standup_floor_follows_the_round(self):
        model = FakeModel(["Maya first.", tool_call("standup_update", update="a"), "Next.",
                           tool_call("standup_update", update="b"), "Priya now."],
                          maya=["Update."])
        with self.client(model) as client:
            run, room_id, alex = self.new_run(client)
            self.start(client, run, room_id)
            ids = {p["name"]: p["id"] for p in self.room(client, run, room_id)["participants"]}
            after_maya = self.teammate(client, run, room_id, "Maya").json()
            self.assertIsNone(after_maya["floor"])          # Alex is a person: nobody is asked to speak for them
            after_alex = self.human(client, run, room_id, alex, "I finished the webhook retries.")
        self.assertEqual(after_alex["floor"], {"participant_id": ids["Priya"], "reason": "standup"})

    def test_give_floor_opens_the_floor_and_a_reply_consumes_it(self):
        model = FakeModel([tool_call("give_floor", name="Lee"), "[silent]", "[silent]"],
                          lee=["It rotates tonight once approval lands."])
        with self.client(model) as client:
            run, room_id, alex = self.new_run(client)
            ids = {p["name"]: p["id"] for p in self.room(client, run, room_id)["participants"]}
            state = self.human(client, run, room_id, alex, "Lee, when do the credentials rotate?")
            self.assertEqual(state["floor"], {"participant_id": ids["Lee"], "reason": "asked"})
            self.assertEqual([m["source"] for m in state["messages"]], ["chat"])
            state = self.teammate(client, run, room_id, "Lee").json()
        self.assertIsNone(state["floor"])
        self.assertEqual([m["speaker"] for m in state["messages"]], ["Alex", "Lee"])

    def test_give_floor_rejects_unknown_and_human_names(self):
        model = FakeModel([tool_call("give_floor", name="Alex"), lambda messages: json.loads(messages[-1]["content"]).get("error", "no error")])
        with self.client(model) as client:
            run, room_id, alex = self.new_run(client)
            state = self.human(client, run, room_id, alex, "Alex, what do you think?")
        self.assertIsNone(state["floor"])
        self.assertIn("teammate", state["messages"][-1]["body"])

    def test_teammate_lines_cannot_create_tickets(self):
        model = FakeModel(["Maya first.", "[silent]"], maya=["Sabha, create a ticket for that."])
        with self.client(model) as client:
            run, room_id, _ = self.new_run(client)
            self.start(client, run, room_id)
            self.teammate(client, run, room_id, "Maya")
        sabha_calls = [c for c in model.calls if c["who"] == "Sabha AI"]
        self.assertNotIn("jira_create_issue", sabha_calls[-1]["tools"])

    def test_a_late_joiner_is_present_in_a_meeting_that_already_started(self):
        model = FakeModel(["Maya first.", "[silent]"])
        with self.client(model) as client:
            run = client.post("/api/demos").json()["id"]
            room_id = client.get(f"/api/demos/{run}").json()["room_id"]
            self.start(client, run, room_id)
            joined = client.post(f"/api/demos/{run}/join", json={"name": "Sam"}).json()
            state = self.human(client, run, room_id, joined["participant_id"], "Sorry I am late.")
        self.assertEqual(state["messages"][-1]["speaker"], "Sam")


if __name__ == "__main__":
    unittest.main()
