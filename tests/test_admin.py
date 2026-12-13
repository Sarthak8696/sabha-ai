"""Exercise workspace access and connector drafts against an isolated Postgres database."""

import json
import os
import secrets
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

try:
    from fastapi.testclient import TestClient
except ImportError:
    TestClient = None

from sabha.storage.control_plane import PostgresControlPlane
from sabha.storage.rooms import RoomStore


TEST_DSN = os.getenv("SABHA_TEST_CONTROL_DSN")


@unittest.skipUnless(TestClient and TEST_DSN, "Set SABHA_TEST_CONTROL_DSN to an isolated Postgres database.")
class AdminTests(unittest.TestCase):
    def setUp(self):
        from sabha.admin import session_hash
        from sabha.web import create_app

        self.db = PostgresControlPlane(TEST_DSN)
        self.db.initialize()
        self.accounts = [uuid4(), uuid4()]
        for tenant, name in zip(self.accounts, ("Amber test", "Indigo test")):
            self.db.create_account(tenant, name)
        self.owner_email = f"{uuid4()}@example.test"
        self.owner = self.db.grant_access(self.accounts[0], uuid4(), self.owner_email, "owner")
        self.other_admin = self.db.grant_access(self.accounts[1], uuid4(), f"{uuid4()}@example.test", "admin")
        self.token = secrets.token_urlsafe(32)
        self.other_token = secrets.token_urlsafe(32)
        expires = datetime.now(timezone.utc) + timedelta(hours=1)
        self.db.issue_admin_session(self.owner, session_hash(self.token), expires)
        self.db.issue_admin_session(self.other_admin, session_hash(self.other_token), expires)
        self.addCleanup(self.remove_test_rows)
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.store = RoomStore(Path(directory.name) / "test.sqlite3")
        self.model = Mock()
        self.app = create_app(store=self.store, control=self.db, allow_local_admin=False, model=lambda: self.model,
                              transcribe=lambda _: "The fixture is blocked on test access.")
        self.scope = f"/api/admin/workspaces/{self.accounts[0]}"
        self.other = f"/api/admin/workspaces/{self.accounts[1]}"

    def remove_test_rows(self):
        with self.db.connect() as connection:
            connection.execute("DELETE FROM sabha_control.accounts WHERE id = ANY(%s)", (self.accounts,))
            connection.execute("DELETE FROM sabha_control.users WHERE id = ANY(%s)", ([self.owner, self.other_admin],))

    def login(self, client):
        response = client.post("/api/admin/session", json={"token": self.token})
        self.assertEqual(response.status_code, 204, response.text)
        self.assertIn("HttpOnly", response.headers["set-cookie"])
        self.assertIn("Secure", response.headers["set-cookie"])
        self.assertIn("SameSite=strict", response.headers["set-cookie"])

    def test_roles_cross_tenant_calls_and_revocation(self):
        with TestClient(self.app, base_url="https://sabha.test") as client:
            self.assertEqual(client.get("/admin").status_code, 200)
            self.assertEqual(client.get("/api/admin/workspaces").status_code, 401)
            self.login(client)
            response = client.get("/api/admin/workspaces")
            self.assertEqual(response.headers["cache-control"], "no-store")
            self.assertEqual([row["id"] for row in response.json()], [str(self.accounts[0])])
            self.assertEqual(client.get(self.other).status_code, 404)
            self.assertEqual(client.put(self.other + "/defaults", json={}).status_code, 404)
            self.assertEqual(client.put(self.other + "/entra-draft", json={}).status_code, 404)
            draft = {"name": "mcp", "kind": "mcp", "description": "Fictional", "version": "1",
                     "url": "https://mcp.example.test"}
            self.assertEqual(client.put(self.other + "/connector-drafts", json=draft).status_code, 404)
            self.assertEqual(client.put(self.other + "/connectors/mcp/enabled", json={"enabled": True}).status_code, 404)
            self.db.grant_access(self.accounts[0], uuid4(), self.owner_email, "member")
            self.assertEqual(client.get(self.scope).status_code, 404)
            self.assertEqual(client.get("/api/admin/workspaces").status_code, 401)
            self.db.grant_access(self.accounts[0], uuid4(), self.owner_email, "owner")
            self.assertEqual(client.delete("/api/admin/session").status_code, 204)
            self.assertEqual(client.post("/api/admin/session", json={"token": self.token}).status_code, 401)
        with TestClient(self.app, base_url="http://sabha.test") as client:
            self.assertEqual(client.post("/api/admin/session", json={"token": self.token}).status_code, 403)

    def test_settings_and_sso_drafts_do_not_overwrite_each_other(self):
        tenant = str(uuid4())
        with TestClient(self.app, base_url="https://sabha.test") as client:
            self.login(client)
            initial = client.get(self.scope).json()["settings"]
            self.assertEqual([initial[key] for key in ("agent_provider", "transcription_provider", "speech_provider")],
                             ["sarvam", "sarvam", "sarvam"])
            self.assertEqual(client.put(self.scope + "/entra-draft", json={"entra_tenant_id": tenant}).status_code, 204)
            self.assertEqual(client.get(self.scope).json()["settings"]["agent_provider"], "sarvam")
            defaults = {"agent_provider": "openai", "transcription_provider": "openai",
                        "speech_provider": "elevenlabs", "meeting_mode": "transcribe"}
            self.assertEqual(client.put(self.scope + "/defaults", json=defaults).status_code, 204)
            self.db.initialize()
            response = client.get(self.scope).json()
            self.assertEqual(response["settings"], {**defaults, "entra_tenant_id": tenant})
            self.assertEqual(client.put(self.scope + "/entra-draft", json={"entra_tenant_id": None}).status_code, 204)
            response = client.get(self.scope).json()
            self.assertEqual(response["settings"], {**defaults, "entra_tenant_id": None})

    def test_unapproved_connectors_stay_disabled_and_do_not_expose_references(self):
        draft = {"name": "jira", "kind": "jira", "description": "Fictional Jira", "version": "1",
                 "url": "https://jira.example.test", "allowed_tools": []}
        with TestClient(self.app, base_url="https://sabha.test") as client:
            self.login(client)
            draft_url = self.scope + "/connector-drafts"
            toggle = self.scope + "/connectors/jira/enabled"
            self.assertEqual(client.put(draft_url, json=draft).status_code, 204)
            self.assertEqual(client.put(toggle, json={"enabled": True}).status_code, 409)
            self.db.put_connector(self.accounts[0], {
                **{key: val for key, val in draft.items() if key != "allowed_tools"},
                "credentials": {"email": "TEST_JIRA_EMAIL", "api_token": "TEST_JIRA_SECRET"},
            })
            self.assertEqual(client.put(draft_url, json={**draft, "url": "https://different.example.test"}).status_code, 409)
            self.assertEqual(client.put(toggle, json={"enabled": True}).status_code, 204)
            response = client.get(self.scope)
            self.assertNotIn("TEST_JIRA", response.text)
            self.assertTrue(response.json()["connectors"][0]["enabled"])
            self.assertTrue(self.db.connectors(self.accounts[0])[0]["enabled"])
            self.assertEqual(client.put(toggle, json={"enabled": False}).status_code, 204)
            self.assertFalse(self.db.connectors(self.accounts[0])[0]["enabled"])

    def test_workspace_library_persists_transcript_and_notes_and_protects_room_routes(self):
        with TestClient(self.app, base_url="https://sabha.test") as client:
            self.login(client)
            meetings = self.scope + "/meetings"
            created = client.post(meetings, json={"title": "Fixture standup"})
            self.assertEqual(created.status_code, 201, created.text)
            room_id = created.json()["id"]
            room_url = f"/api/rooms/{room_id}"
            room = client.get(room_url).json()
            self.assertEqual(room["title"], "Fixture standup")
            participant = room["participants"][0]["id"]
            event_id = str(uuid4())
            self.assertEqual(client.post(room_url + "/start", json={
                "mode": "transcribe", "present_ids": [participant],
            }).status_code, 200)
            self.model.reply.side_effect = [
                {"tool_calls": [{"type": "function", "id": "note", "function": {
                    "name": "save_meeting_note", "arguments": json.dumps({"kind": "blocker", "body": "Needs test access."}),
                }}]},
                {"content": ""},
            ]
            audio_args = {"params": {"participant_id": participant, "event_id": event_id},
                          "content": b"audio fixture", "headers": {"content-type": "audio/webm"}}
            self.assertEqual(client.post(room_url + "/audio", **audio_args).status_code, 200)
            listed = client.get(meetings).json()
            self.assertEqual([(item["title"], item["turns"], item["mode"]) for item in listed],
                             [("Fixture standup", 1, "transcribe")])
            archive = client.get(meetings + f"/{room_id}").json()
            self.assertEqual(archive["messages"][0]["speaker"], "Priya")
            self.assertEqual(archive["messages"][0]["body"], "The fixture is blocked on test access.")
            self.assertEqual(archive["notes"], [{"event_id": event_id, "kind": "blocker", "body": "Needs test access."}])
            demo_id = client.post("/api/rooms").json()["id"]
            self.assertEqual(client.get(meetings + f"/{demo_id}").status_code, 404)

            with TestClient(self.app, base_url="https://sabha.test") as outsider:
                self.assertEqual(outsider.get(room_url).status_code, 404)
                self.assertEqual(outsider.post("/api/admin/session", json={"token": self.other_token}).status_code, 204)
                self.assertEqual(outsider.get(self.other + "/meetings").json(), [])
                self.assertEqual(outsider.get(self.other + f"/meetings/{room_id}").status_code, 404)
                self.assertEqual(outsider.get(room_url).status_code, 404)
                self.assertEqual(outsider.post(room_url + "/messages", json={
                    "participant_id": participant, "event_id": str(uuid4()), "text": "Fixture",
                }).status_code, 404)
                self.assertEqual(outsider.post(room_url + "/start", json={
                    "mode": "transcribe", "present_ids": [participant],
                }).status_code, 404)
                self.assertEqual(outsider.post(room_url + "/silence", json={"after_position": 0}).status_code, 404)
                self.assertEqual(outsider.post(room_url + "/audio", **audio_args).status_code, 404)
                self.assertEqual(outsider.get(room_url + f"/messages/{event_id}/speech").status_code, 404)
            client.delete("/api/admin/session")
            self.assertEqual(client.get(room_url).status_code, 404)

    def test_dashboard_anchors_followups_and_scopes_links_to_the_workspace(self):
        def record_fixture(account, entries):
            room_id = self.store.create(workspace_id=str(account), title="Fixture meeting")
            with self.store.turn(room_id) as room:
                person = room.details()[0][0]
                event_id = str(uuid4())
                room.append(event_id, person["id"], person["name"], "chat", "Fixture update.")
                for kind, body in entries:
                    room.add_note(event_id, kind, body)
            return room_id, event_id

        with TestClient(self.app, base_url="https://sabha.test") as client:
            self.login(client)
            path = self.scope + "/dashboard"
            room_id, event_id = record_fixture(self.accounts[0], [
                ("blocker", "Release is waiting on staging."), ("blocker", "Staging needs a test account."),
                ("note", "Use the fictional staging environment."),
            ])
            record_fixture(self.accounts[1], [("blocker", "Different workspace")])
            state = client.get(path).json()
            self.assertEqual(len(state["blockers"]), 2)
            blocked, waiting = state["blockers"]
            self.assertEqual((blocked["room_id"], blocked["event_id"]), (room_id, event_id))
            note = state["recent_notes"][0]
            self.assertEqual(client.put(path + f"/items/{note['id']}", json={"marked": True}).status_code, 204)
            link = path + f"/dependencies/{blocked['id']}/{waiting['id']}"
            for _ in range(2):
                self.assertEqual(client.put(link, json={"linked": True}).status_code, 204)
            self.assertEqual(client.get(path).json()["dependencies"], [
                {"blocker_id": blocked["id"], "waits_for_id": waiting["id"]},
            ])
            marker = path + f"/items/{waiting['id']}"
            self.assertEqual(client.put(marker, json={"marked": True}).status_code, 204)
            state = client.get(path).json()
            self.assertEqual([item["id"] for item in state["important_notes"]], [note["id"]])
            self.assertEqual([item["id"] for item in state["resolved"]], [waiting["id"]])
            self.assertEqual(state["dependencies"], [])
            self.assertEqual(client.put(marker, json={"marked": False}).status_code, 204)
            self.assertEqual(len(client.get(path).json()["dependencies"]), 1)
            with TestClient(self.app, base_url="https://sabha.test") as outsider:
                self.assertEqual(outsider.post("/api/admin/session", json={"token": self.other_token}).status_code, 204)
                foreign = self.other + "/dashboard"
                other_item = outsider.get(foreign).json()["blockers"][0]["id"]
                self.assertEqual(client.put(path + f"/dependencies/{blocked['id']}/{other_item}",
                                            json={"linked": True}).status_code, 404)
                self.assertEqual(outsider.put(foreign + f"/items/{note['id']}", json={"marked": True}).status_code, 404)
                self.assertEqual(outsider.get(path).status_code, 404)

    def test_dashboard_tickets_are_read_only_and_require_an_enabled_workspace_connector(self):
        jira = {"name": "jira", "kind": "jira", "description": "Fixture Jira", "version": "1",
                "url": "https://jira.example.test", "enabled": True,
                "credentials": {"email": "SABHA_FIXTURE_JIRA_EMAIL", "api_token": "SABHA_FIXTURE_JIRA_TOKEN"}}
        self.db.put_connector(self.accounts[0], jira)
        payload = {"issues": [{"key": "TEST-8", "fields": {"summary": "Update fictional fixture",
                    "status": {"name": "Open"}, "created": "2026-01-01T09:00:00.000+0000"}}]}
        env = {"SABHA_FIXTURE_JIRA_EMAIL": "jira@example.test", "SABHA_FIXTURE_JIRA_TOKEN": "fictional"}
        with TestClient(self.app, base_url="https://sabha.test") as client, patch.dict(os.environ, env), \
                patch("sabha.connectors.native.request_json", return_value=payload) as read:
            self.login(client)
            endpoint = "/dashboard/tickets/jira"
            self.assertEqual(client.get(self.other + endpoint).status_code, 404)
            read.assert_not_called()
            result = client.get(self.scope + endpoint)
            self.assertEqual(result.status_code, 200, result.text)
            self.assertEqual(result.headers["cache-control"], "no-store")
            self.assertEqual(result.json()[0]["url"], "https://jira.example.test/browse/TEST-8")
            url, _headers = read.call_args.args
            jql = parse_qs(urlsplit(url).query)["jql"][0]
            self.assertEqual(jql, "created >= -14d ORDER BY created DESC")
            self.assertEqual(client.put(self.scope + "/connectors/jira/enabled", json={"enabled": False}).status_code, 204)
            self.assertEqual(client.get(self.scope + endpoint).status_code, 404)
            read.assert_called_once()

    def test_teams_invites_are_scoped_validated_and_safe_to_retry(self):
        with TestClient(self.app, base_url="https://sabha.test") as client:
            self.login(client)
            url = self.scope + "/teams-invites"
            invite = {"title": "Pilot standup", "starts_at": "2027-01-05T11:45:00+05:30",
                      "join_url": "https://teams.microsoft.com/meet/000?context=fixture"}
            self.assertEqual(client.post(url, json={**invite, "starts_at": "2027-01-05T11:45:00"}).status_code, 422)
            self.assertEqual(client.post(url, json={
                **invite, "join_url": "https://teams.microsoft.com.example.test/meet/000",
            }).status_code, 422)
            self.assertEqual(client.post(url, json=invite).status_code, 204)
            self.assertEqual(client.post(url, json={**invite, "title": "Updated standup"}).status_code, 204)
            listing = client.get(url).json()
            self.assertEqual(len(listing), 1)
            self.assertEqual(listing[0]["title"], "Updated standup")
            self.assertEqual(datetime.fromisoformat(listing[0]["starts_at"]),
                             datetime(2027, 1, 5, 6, 15, tzinfo=timezone.utc))
            invite_id = listing[0]["id"]
            with TestClient(self.app, base_url="https://sabha.test") as outsider:
                self.assertEqual(outsider.post("/api/admin/session", json={"token": self.other_token}).status_code, 204)
                other_url = self.other + "/teams-invites"
                self.assertEqual(outsider.get(other_url).json(), [])
                self.assertEqual(outsider.delete(other_url + f"/{invite_id}").status_code, 404)
            self.assertEqual(client.delete(url + f"/{invite_id}").status_code, 204)
            self.assertEqual(client.get(url).json(), [])
