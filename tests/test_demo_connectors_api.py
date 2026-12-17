"""Verify the demo workspace lists Jira and GitLab, lets a person switch them, and the agent obeys the switch."""

import json
import re
import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from uuid import uuid4

from fastapi.testclient import TestClient

from sabha.demo import ASSETS, create_demo_app
from sabha.storage.rooms import RoomStore


class Model:
    def __init__(self):
        self.tools = []

    def reply(self, messages, tools):
        if messages[0]["content"].startswith("You are Sabha AI"):
            self.tools.append(sorted(tool["function"]["name"] for tool in tools))
        return {"content": "[silent]"}


class DemoConnectorApiTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.store = RoomStore(Path(directory.name) / "demo.sqlite3")
        self.model = Model()

    def client(self):
        return TestClient(create_demo_app(self.store, poll_seconds=0.02, voice_enabled=True,
                                          model=lambda: self.model, transcribe=lambda path: "",
                                          speech=lambda text: BytesIO(b"audio"), score_turn=bool))

    def test_the_workspace_lists_jira_and_gitlab_as_approved_enabled_connectors(self):
        with self.client() as client:
            run = client.post("/api/demos").json()["id"]
            listed = client.get(f"/api/demos/{run}/workspace/connectors")
        self.assertEqual(listed.status_code, 200)
        connectors = {item["name"]: item for item in listed.json()}
        self.assertEqual(set(connectors), {"jira", "gitlab"})
        for name, kind in (("jira", "jira"), ("gitlab", "gitlab")):
            item = connectors[name]
            self.assertEqual((item["kind"], item["enabled"], item["operator_approved"]), (kind, True, True))
            self.assertEqual(item["allowed_tools"], ["search", "issue", "create_issue"])
            self.assertTrue(item["url"].startswith("https://") and item["description"] and item["version"])

    def test_a_connector_can_be_switched_off_and_on_for_one_run_only(self):
        with self.client() as client:
            run, other = (client.post("/api/demos").json()["id"] for _ in range(2))
            path = f"/api/demos/{run}/workspace/connectors/jira/enabled"
            self.assertEqual(client.put(path, json={"enabled": False}).status_code, 204)
            enabled = lambda demo: {item["name"]: item["enabled"] for item in
                                    client.get(f"/api/demos/{demo}/workspace/connectors").json()}
            self.assertEqual(enabled(run), {"gitlab": True, "jira": False})
            self.assertEqual(enabled(other), {"gitlab": True, "jira": True})
            self.assertEqual(client.put(path, json={"enabled": True}).status_code, 204)
            self.assertEqual(enabled(run), {"gitlab": True, "jira": True})

    def test_unknown_connectors_and_runs_are_not_found_and_bad_bodies_are_rejected(self):
        with self.client() as client:
            run = client.post("/api/demos").json()["id"]
            statuses = [
                client.put(f"/api/demos/{run}/workspace/connectors/linear/enabled", json={"enabled": False}).status_code,
                client.put(f"/api/demos/{uuid4()}/workspace/connectors/jira/enabled", json={"enabled": False}).status_code,
                client.get(f"/api/demos/{uuid4()}/workspace/connectors").status_code,
                client.put(f"/api/demos/{run}/workspace/connectors/jira/enabled", json={"enabled": "maybe"}).status_code,
                client.put(f"/api/demos/{run}/workspace/connectors/Jira%20X/enabled", json={"enabled": False}).status_code,
            ]
        self.assertEqual(statuses, [404, 404, 404, 422, 422])

    def test_switching_jira_off_takes_its_tools_away_from_sabha_in_the_room(self):
        with self.client() as client:
            run = client.post("/api/demos").json()["id"]
            joined = client.post(f"/api/demos/{run}/join", json={"name": "Alex"}).json()
            client.put(f"/api/demos/{run}/workspace/connectors/jira/enabled", json={"enabled": False})
            client.post(f"/api/rooms/{joined['room_id']}/messages", params={"demoRun": run}, json={
                "participant_id": joined["participant_id"], "event_id": str(uuid4()), "text": "File a Jira ticket."})
        offered = self.model.tools[-1]
        self.assertNotIn("jira_create_issue", offered)
        self.assertIn("gitlab_create_issue", offered)

    def test_brand_glyphs_exist_in_the_icon_sprite_and_the_demo_does_not_hide_integrations(self):
        sprite = (ASSETS / "icons.svg").read_text(encoding="utf-8")
        for brand in ("jira", "gitlab"):
            self.assertRegex(sprite, rf'<symbol id="brand-{brand}" viewBox="0 0 24 24">\s*<path d="[^"]+"/>')
        hidden = re.search(r':root\[data-demo\] :is\(([^)]*)\)', (ASSETS / "admin.css").read_text(encoding="utf-8")).group(1)
        self.assertNotIn('a[href="#integrations"]', hidden)
        self.assertIn("#new-connector", hidden)
        demo_panels = re.search(r'\["overview"[^\]]*\]', (ASSETS / "admin.js").read_text(encoding="utf-8")).group(0)
        self.assertIn('"integrations"', demo_panels)


if __name__ == "__main__":
    unittest.main()
