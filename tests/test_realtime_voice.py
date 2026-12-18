import os
import tempfile
import unittest
from pathlib import Path
from time import sleep
from unittest.mock import patch
from http.client import IncompleteRead
from urllib.error import HTTPError

from fastapi.testclient import TestClient

from sabha.demo import create_demo_app
from sabha.realtime_voice import build_session, realtime_settings
from sabha.storage.rooms import RoomStore

OFFER = ("v=0\r\no=- 1 1 IN IP4 127.0.0.1\r\ns=-\r\nt=0 0\r\n"
         "m=audio 9 UDP/TLS/RTP/SAVPF 111\r\nc=IN IP4 0.0.0.0\r\n")
ANSWER = "v=0\r\no=- 2 2 IN IP4 127.0.0.1\r\ns=-\r\nt=0 0\r\n"
SDP = {"Content-Type": "application/sdp"}


class TurnDetectionTests(unittest.TestCase):
    """A small noise must not cut Sabha off, so speech has to be louder than the provider's default before it counts."""

    def turn_detection(self, **environ):
        return build_session(realtime_settings(environ), "Be brief.", [])["audio"]["input"]["turn_detection"]

    def test_speech_must_clear_a_higher_bar_than_the_providers_default(self):
        detection = self.turn_detection()
        self.assertEqual(detection["type"], "server_vad")
        self.assertGreater(detection["threshold"], 0.5)     # the provider's default
        self.assertGreaterEqual(detection["silence_duration_ms"], 600)
        self.assertTrue(detection["create_response"] and detection["interrupt_response"])

    def test_the_bar_can_be_tuned_from_the_environment_and_bad_values_are_refused(self):
        self.assertEqual(self.turn_detection(SABHA_REALTIME_VAD_THRESHOLD="0.85")["threshold"], 0.85)
        for bad in ("0", "1", "1.5", "-0.2", "loud", "nan"):
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, "SABHA_REALTIME_VAD_THRESHOLD"):
                realtime_settings({"SABHA_REALTIME_VAD_THRESHOLD": bad})


class SessionCapSettingTests(unittest.TestCase):
    def test_a_run_has_no_cap_on_its_sessions_unless_one_is_set(self):
        self.assertIsNone(realtime_settings({}).sessions_per_run)
        self.assertEqual(realtime_settings({"SABHA_REALTIME_SESSIONS_PER_RUN": "2"}).sessions_per_run, 2)
        for bad in ("0", "21", "many"):
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, "SABHA_REALTIME_SESSIONS_PER_RUN"):
                realtime_settings({"SABHA_REALTIME_SESSIONS_PER_RUN": bad})


class RealtimeVoiceTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.store = RoomStore(Path(directory.name) / "demo.sqlite3")
        self.calls = []
        self.hangups = []
        self.failure = None

    def open_call(self, sdp, session, identity):
        if self.failure:
            raise self.failure
        self.calls.append({"sdp": sdp, "session": session, "identity": identity})
        return ANSWER, "rtc_test"

    def hang_up(self, call_id):
        self.hangups.append(call_id)
        raise RuntimeError("the provider refused the hang-up")

    def client(self, enabled=True):
        return TestClient(create_demo_app(self.store, poll_seconds=0.02, voice_enabled=False,
                                          realtime_enabled=enabled, realtime_call=self.open_call,
                                          realtime_hangup=self.hang_up))

    def new_run(self, client):
        return "/api/demos/" + client.post("/api/demos").json()["id"]

    # ---- availability

    def test_it_is_on_whenever_the_key_is_set_unless_it_is_switched_off(self):
        def status(**env):
            with patch.dict("os.environ", {"SABHA_DEMO_REALTIME": "", "OPENAI_API_KEY": "", **env}):
                with TestClient(create_demo_app(self.store, voice_enabled=False)) as client:
                    return client.get("/api/demo/realtime").json(), client
        keyless, client = status()
        self.assertEqual(keyless["available"], False)
        self.assertIn("OPENAI_API_KEY", keyless["detail"])
        self.assertEqual(client.post(self.new_run(client) + "/realtime", content=OFFER, headers=SDP).status_code, 503)
        keyed, _ = status(OPENAI_API_KEY="test-key")
        self.assertEqual(keyed, {"available": True, "seconds": 120, "room_seconds": 300})
        self.assertEqual(status(OPENAI_API_KEY="test-key", SABHA_DEMO_REALTIME="1")[0]["available"], True)
        for off in ("0", "false", "off"):
            switched_off, _ = status(OPENAI_API_KEY="test-key", SABHA_DEMO_REALTIME=off)
            self.assertEqual(switched_off["available"], False)
            self.assertIn("off", switched_off["detail"])
        explicit, _ = status(SABHA_DEMO_REALTIME="1")
        self.assertIn("OPENAI_API_KEY", explicit["detail"])

    # ---- the handshake

    def test_the_browsers_offer_is_forwarded_with_a_session_only_the_server_can_build(self):
        with self.client() as client:
            run = self.new_run(client)
            result = client.post(run + "/realtime?model=other&voice=other", content=OFFER, headers=SDP)
            self.assertEqual(result.status_code, 200, result.text)
            self.assertEqual(result.text, ANSWER)
            self.assertEqual(result.headers["content-type"].split(";")[0], "application/sdp")
            self.assertEqual(result.headers["Cache-Control"], "no-store")
            self.assertEqual(result.headers["X-Sabha-Realtime-Seconds"], "120")
            self.assertTrue(result.headers["X-Sabha-Realtime-Session"])
        (call,) = self.calls
        session = call["session"]
        self.assertEqual(call["sdp"], OFFER)
        self.assertEqual((session["type"], session["model"]), ("realtime", "gpt-realtime-2.1"))
        self.assertEqual(session["audio"]["output"]["voice"], "marin")
        self.assertTrue(session["audio"]["input"]["transcription"]["model"])
        self.assertEqual([tool["name"] for tool in session["tools"]], ["search_workspace", "read_workspace_records"])
        self.assertTrue(all(tool["type"] == "function" and "function" not in tool for tool in session["tools"]))
        self.assertIn("read-only", session["instructions"])
        self.assertIn("tool", session["instructions"].casefold())
        self.assertNotIn(run.rsplit("/", 1)[1], str(session))   # the run id is not sent to the provider
        self.assertNotIn(run.rsplit("/", 1)[1], call["identity"])

    def test_the_model_voice_and_limits_come_from_the_environment(self):
        env = {"SABHA_REALTIME_MODEL": "gpt-realtime-3", "SABHA_REALTIME_VOICE": "cedar",
               "SABHA_REALTIME_SESSION_SECONDS": "45"}
        with patch.dict("os.environ", env), self.client() as client:
            run = self.new_run(client)
            result = client.post(run + "/realtime", content=OFFER, headers=SDP)
            self.assertEqual(result.headers["X-Sabha-Realtime-Seconds"], "45")
        session = self.calls[0]["session"]
        self.assertEqual((session["model"], session["audio"]["output"]["voice"]), ("gpt-realtime-3", "cedar"))
        with patch.dict("os.environ", {"SABHA_REALTIME_SESSION_SECONDS": "0"}):
            with self.assertRaises(ValueError):
                create_demo_app(self.store, realtime_enabled=True)

    def test_bad_offers_are_refused_before_any_provider_call(self):
        with self.client() as client:
            run = self.new_run(client)
            self.assertEqual(client.post(run + "/realtime", content=OFFER,
                                         headers={"Content-Type": "text/plain"}).status_code, 415)
            self.assertEqual(client.post(run + "/realtime", content="x" * 40_000, headers=SDP).status_code, 413)
            self.assertEqual(client.post(run + "/realtime", content="hello", headers=SDP).status_code, 422)
            self.assertEqual(client.post(run + "/realtime", content="v=0\r\ns=-\r\n", headers=SDP).status_code, 422)   # no audio
            missing = "/api/demos/00000000-0000-4000-8000-000000000000"
            self.assertEqual(client.post(missing + "/realtime", content=OFFER, headers=SDP).status_code, 404)
        self.assertEqual(self.calls, [])

    def test_a_provider_failure_is_a_clear_error_that_hides_the_providers_reply(self):
        self.failure = HTTPError("https://provider.invalid", 401, "bad key sk-secret-value", {}, None)
        with self.client() as client:
            result = client.post(self.new_run(client) + "/realtime", content=OFFER, headers=SDP)
            self.assertEqual(result.status_code, 502)
            self.assertNotIn("secret", result.text)
            self.assertNotIn("401", result.text)
            self.failure = TimeoutError("slow")
            self.assertEqual(client.post(self.new_run(client) + "/realtime", content=OFFER, headers=SDP).status_code, 502)
            self.failure = IncompleteRead(b"partial")   # a dropped connection that is not an OSError
            self.assertEqual(client.post(self.new_run(client) + "/realtime", content=OFFER, headers=SDP).status_code, 502)

    # ---- spend limits

    def test_a_start_that_fails_does_not_use_up_one_of_the_runs_sessions(self):
        with patch.dict("os.environ", {"SABHA_REALTIME_SESSIONS_PER_RUN": "2"}), self.client() as client:
            run = self.new_run(client)
            self.failure = TimeoutError("slow")
            for _ in range(3):
                self.assertEqual(client.post(run + "/realtime", content=OFFER, headers=SDP).status_code, 502)
            self.failure = None
            for _ in range(2):
                self.assertEqual(client.post(run + "/realtime", content=OFFER, headers=SDP).status_code, 200)
            self.assertEqual(client.post(run + "/realtime", content=OFFER, headers=SDP).status_code, 429)

    def test_a_run_can_start_as_many_sessions_as_it_likes_when_no_cap_is_set(self):
        with patch.dict("os.environ"), self.client() as client:
            os.environ.pop("SABHA_REALTIME_SESSIONS_PER_RUN", None)
            run = self.new_run(client)
            for _ in range(6):   # the old cap was 3
                self.assertEqual(client.post(run + "/realtime", content=OFFER, headers=SDP).status_code, 200)
        self.assertEqual(len(self.calls), 6)

    def test_an_operator_can_still_cap_the_sessions_of_a_run(self):
        with patch.dict("os.environ", {"SABHA_REALTIME_SESSIONS_PER_RUN": "2"}), self.client() as client:
            run = self.new_run(client)
            for _ in range(2):
                self.assertEqual(client.post(run + "/realtime", content=OFFER, headers=SDP).status_code, 200)
            blocked = client.post(run + "/realtime", content=OFFER, headers=SDP)
            self.assertEqual(blocked.status_code, 429)
            self.assertEqual(blocked.headers["X-Sabha-Limit"], "run")
            self.assertEqual(client.post(self.new_run(client) + "/realtime", content=OFFER, headers=SDP).status_code, 200)
        self.assertEqual(len(self.calls), 3)

    def test_sessions_share_the_daily_limit_across_runs_and_restarts(self):
        with patch.dict("os.environ", {"SABHA_DEMO_VOICE_DAILY_LIMIT": "10"}):
            with self.client() as client:
                self.assertEqual(client.post(self.new_run(client) + "/realtime", content=OFFER, headers=SDP).status_code, 200)
            with self.client() as client:
                blocked = client.post(self.new_run(client) + "/realtime", content=OFFER, headers=SDP)
                self.assertEqual(blocked.status_code, 429)
                self.assertIn("today’s voice limit", blocked.json()["detail"])
        self.assertEqual(len(self.calls), 1)

    def test_without_a_configured_daily_limit_the_day_still_has_one(self):
        with patch.dict("os.environ"):
            os.environ.pop("SABHA_DEMO_VOICE_DAILY_LIMIT", None)
            with self.client() as client:
                started = 0
                for _ in range(10):   # ten runs of three sessions each is the day's allowance at ten units apiece
                    run = self.new_run(client)
                    for _ in range(3):
                        started += client.post(run + "/realtime", content=OFFER, headers=SDP).status_code == 200
                self.assertEqual(started, 30)
                blocked = client.post(self.new_run(client) + "/realtime", content=OFFER, headers=SDP)
                self.assertEqual(blocked.status_code, 429)
                self.assertIn("today’s voice limit", blocked.json()["detail"])
        self.assertEqual(len(self.calls), 30)

    def test_a_session_that_outlives_its_time_is_hung_up_by_the_server(self):
        with patch.dict("os.environ", {"SABHA_REALTIME_SESSION_SECONDS": "1"}), \
                patch("sabha.realtime_voice.HANGUP_GRACE_SECONDS", 0), self.client() as client:
            run = self.new_run(client)
            self.assertEqual(client.post(run + "/realtime", content=OFFER, headers=SDP).status_code, 200)
            self.assertEqual(self.hangups, [])
            sleep(1.6)
            self.assertEqual(self.hangups, ["rtc_test"])
            self.assertEqual(client.get("/api/demo/realtime").status_code, 200)   # a failed hang-up is not fatal

    # ---- the workspace tools the model calls through the browser

    def tool(self, client, run, name, arguments):
        return client.post(f"{run}/realtime/tools/{name}", json={"arguments": arguments})

    def test_the_search_tool_reads_this_runs_records_and_returns_sources(self):
        with self.client() as client:
            run = self.new_run(client)
            result = self.tool(client, run, "search_workspace", {"query": "Checkout rollout"})
            self.assertEqual(result.status_code, 200, result.text)
            body = result.json()
            self.assertIn("Checkout rollout", {record.get("title") for record in body["result"]["records"]})
            self.assertIn("REL-218", {source.get("key") for source in body["sources"]})
            allowed = {"id", "key", "title", "url", "speaker", "room_id", "event_id"}
            self.assertTrue(all(set(source) <= allowed for source in body["sources"]))
            self.assertLessEqual(len(body["sources"]), 6)
            ids = [record["id"] for record in body["result"]["records"]][:2]
            read = self.tool(client, run, "read_workspace_records", {"ids": ids})
            self.assertEqual({record["id"] for record in read.json()["result"]["records"]}, set(ids))
        self.assertEqual(self.calls, [])   # reading records never calls the provider

    def test_tool_calls_are_checked_before_they_run(self):
        with self.client() as client:
            run = self.new_run(client)
            self.assertEqual(self.tool(client, run, "delete_everything", {}).status_code, 404)
            self.assertEqual(self.tool(client, run, "search_workspace", {"query": "x", "extra": 1}).status_code, 422)
            self.assertEqual(self.tool(client, run, "search_workspace", {"query": 7}).status_code, 422)
            self.assertEqual(self.tool(client, run, "search_workspace", {"query": "x" * 300}).status_code, 422)
            self.assertEqual(self.tool(client, run, "search_workspace", {"query": "x", "category": "nope"}).status_code, 422)
            self.assertEqual(self.tool(client, run, "search_workspace", {"query": "x", "category": ["a"]}).status_code, 422)
            self.assertEqual(self.tool(client, run, "search_workspace", {"query": "x", "category": {"a": 1}}).status_code, 422)
            self.assertEqual(self.tool(client, run, "read_workspace_records", {"ids": "REL-218"}).status_code, 422)
            self.assertEqual(self.tool(client, run, "read_workspace_records", {"ids": ["a"] * 7}).status_code, 422)
            missing = "/api/demos/00000000-0000-4000-8000-000000000000"
            self.assertEqual(self.tool(client, missing, "search_workspace", {"query": "x"}).status_code, 404)
        with self.client(enabled=False) as client:
            run = self.new_run(client)
            self.assertEqual(self.tool(client, run, "search_workspace", {"query": "x"}).status_code, 503)


if __name__ == "__main__":
    unittest.main()
