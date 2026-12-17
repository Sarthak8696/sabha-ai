"""Verify a ticket request in the live demo room creates a real, visible ticket."""

import json
import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from uuid import uuid4

from fastapi.testclient import TestClient

from sabha.demo import create_demo_app
from sabha.storage.rooms import RoomStore


def tool_call(name, **arguments):
    return {"tool_calls": [{"id": "call-1", "type": "function", "function": {
        "name": name, "arguments": json.dumps(arguments)}}]}


class ScriptedModel:
    def __init__(self, *replies):
        self.replies = iter(replies)
        self.tool_names = []

    def reply(self, messages, tools):
        self.tool_names.append([tool["function"]["name"] for tool in tools])
        reply = next(self.replies)
        if callable(reply):
            reply = reply(messages)
        return {"content": reply} if isinstance(reply, str) else reply


class DemoTicketApiTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.store = RoomStore(Path(directory.name) / "demo.sqlite3")

    def client(self, model):
        return TestClient(create_demo_app(self.store, poll_seconds=0.02, voice_enabled=True, model=lambda: model,
                                          transcribe=lambda path: "", speech=lambda text: BytesIO(b"audio"),
                                          score_turn=bool))

    def live_room(self, client):
        run = client.post("/api/demos").json()["id"]
        joined = client.post(f"/api/demos/{run}/join", json={"name": "Alex"}).json()
        room = client.get(f"/api/rooms/{joined['room_id']}", params={"demoRun": run}).json()
        room["visitor"] = joined["participant_id"]
        return run, room

    def say(self, client, run, room, text, event_id=None):
        response = client.post(f"/api/rooms/{room['id']}/messages", params={"demoRun": run}, json={
            "participant_id": room["visitor"], "event_id": event_id or str(uuid4()), "text": text})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def test_a_request_creates_the_ticket_and_it_appears_in_the_workspace(self):
        def report(messages):
            result = json.loads(messages[-1]["content"])
            return f"Filed {result['key']} for Lee: {result['title']}."

        model = ScriptedModel(tool_call("jira_create_issue", project="REL", title="Add retry to the webhook",
                                        assignee="Lee"), report)
        with self.client(model) as client:
            run, room = self.live_room(client)
            event_id = str(uuid4())
            state = self.say(client, run, room, "Sabha, create a Jira ticket to add retry to the webhook, for Lee.",
                             event_id)
            self.assertEqual(state["messages"][-1]["body"], "Filed REL-221 for Lee: Add retry to the webhook.")
            [action] = state["actions"]
            self.assertEqual((action["event_id"], action["tool"]), (event_id, "jira_create_issue"))
            self.assertEqual(action["payload"]["url"], f"/admin?run={run}&ticket=REL-221#tickets")
            tickets = client.get(f"/api/demos/{run}/workspace/tickets").json()
            created = next(ticket for ticket in tickets if ticket["key"] == "REL-221")
            self.assertEqual((created["owner"], created["tracker"], created["reporter"]),
                             ("Lee", "jira", "Alex"))
            self.assertIn("jira_create_issue", model.tool_names[0])
            self.assertIn("gitlab_create_issue", model.tool_names[0])
            other = client.post("/api/demos").json()["id"]
            other_keys = {ticket["key"] for ticket in client.get(f"/api/demos/{other}/workspace/tickets").json()}
            self.assertNotIn("REL-221", other_keys)

    def test_a_retried_request_with_the_same_event_does_not_create_a_second_ticket(self):
        model = ScriptedModel(tool_call("jira_create_issue", project="REL", title="Add retry"), "Filed it.")
        with self.client(model) as client:
            run, room = self.live_room(client)
            event_id = str(uuid4())
            first = self.say(client, run, room, "Sabha, file a ticket to add retry.", event_id)
            again = self.say(client, run, room, "Sabha, file a ticket to add retry.", event_id)
        self.assertEqual(first, again)
        self.assertEqual(len(again["actions"]), 1)


if __name__ == "__main__":
    unittest.main()
