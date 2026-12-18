"""Verify who can speak aloud, in which voice, and that missing voices fail honestly."""

import json
import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from fastapi import HTTPException
from fastapi.testclient import TestClient

from sabha import web
from sabha.demo import create_demo_app
from sabha.demo_voice import demo_voice_configuration_issue
from sabha.storage.rooms import RoomStore
from sabha.web import DEFAULT_ELEVENLABS_VOICE, configured_speech, teammate_voice_ids


class Model:
    def __init__(self):
        self.spoken = False

    def reply(self, messages, tools):
        if not messages[0]["content"].startswith("You are Sabha AI"):
            return {"content": "I will have the staging result by noon."}
        if self.spoken:
            return {"content": "[silent]"}
        self.spoken = True
        return {"content": "Welcome, everyone. Maya, would you like to start?"}


class VoiceConfigurationTests(unittest.TestCase):
    def test_elevenlabs_defaults_to_a_premade_voice_and_honors_overrides(self):
        env = {"SABHA_TTS_PROVIDER": "elevenlabs", "ELEVENLABS_API_KEY": "test-key"}
        with patch.dict("os.environ", env, clear=True), patch("sabha.providers.speech.urlopen") as request:
            configured_speech("Hello.")
            self.assertIn(f"/text-to-speech/{DEFAULT_ELEVENLABS_VOICE}/stream", request.call_args.args[0].full_url)
        with patch.dict("os.environ", {**env, "ELEVENLABS_VOICE_ID": "custom"}, clear=True), \
                patch("sabha.providers.speech.urlopen") as request:
            configured_speech("Hello.")
            self.assertIn("/text-to-speech/custom/stream", request.call_args.args[0].full_url)
            configured_speech("Hello.", voice="maya-voice")
            self.assertIn("/text-to-speech/maya-voice/stream", request.call_args.args[0].full_url)

    def test_a_teammate_voice_is_ignored_by_providers_that_have_no_such_voices(self):
        with patch.dict("os.environ", {"SABHA_TTS_PROVIDER": "openai", "OPENAI_API_KEY": "k"}, clear=True), \
                patch("sabha.providers.speech.urlopen") as request:
            configured_speech("Hello.", voice="maya-voice")
            self.assertNotIn("maya-voice", request.call_args.args[0].data.decode())

    def test_teammate_voice_ids_are_parsed_strictly(self):
        self.assertEqual(teammate_voice_ids({}), {})
        self.assertEqual(teammate_voice_ids({"ELEVENLABS_TEAMMATE_VOICE_IDS": ""}), {})
        self.assertEqual(teammate_voice_ids({"ELEVENLABS_TEAMMATE_VOICE_IDS": " Maya=abc123 , priya=DEF456 "}),
                         {"maya": "abc123", "priya": "DEF456"})
        for bad in ("maya", "=abc", "maya=", "maya=has space", "maya=ab/cd", "maya=" + "x" * 65):
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, "ELEVENLABS_TEAMMATE_VOICE_IDS"):
                teammate_voice_ids({"ELEVENLABS_TEAMMATE_VOICE_IDS": bad})

    def test_elevenlabs_needs_only_its_api_key_for_the_demo(self):
        env = {"SABHA_AGENT_PROVIDER": "openai", "SABHA_STT_PROVIDER": "openai", "SABHA_TTS_PROVIDER": "elevenlabs",
               "OPENAI_API_KEY": "k", "ELEVENLABS_API_KEY": "k"}
        with patch.dict("os.environ", env, clear=True):
            self.assertIsNone(demo_voice_configuration_issue())
        with patch.dict("os.environ", {**env, "ELEVENLABS_API_KEY": ""}, clear=True):
            self.assertIn("ELEVENLABS_API_KEY", demo_voice_configuration_issue())


class OpenAITeammateVoiceTests(unittest.TestCase):
    def test_a_teammate_is_spoken_in_their_openai_voice_whichever_provider_speaks_for_sabha(self):
        env = {"SABHA_TTS_PROVIDER": "sarvam", "SARVAM_API_KEY": "s", "OPENAI_API_KEY": "k"}
        with patch.dict("os.environ", env, clear=True), patch("sabha.providers.speech.urlopen") as request:
            configured_speech("Hello.", voice="openai:coral")
        sent = request.call_args.args[0]
        self.assertEqual(sent.full_url, "https://api.openai.com/v1/audio/speech")
        self.assertEqual(json.loads(sent.data)["voice"], "coral")

    def test_sabha_keeps_her_own_openai_voice(self):
        with patch.dict("os.environ", {"SABHA_TTS_PROVIDER": "openai", "OPENAI_API_KEY": "k"}, clear=True), \
                patch("sabha.providers.speech.urlopen") as request:
            configured_speech("Hello.")
        self.assertEqual(json.loads(request.call_args.args[0].data)["voice"], "ash")

    def test_an_openai_teammate_voice_needs_the_openai_key(self):
        with patch.dict("os.environ", {"SABHA_TTS_PROVIDER": "sarvam", "SARVAM_API_KEY": "s"}, clear=True), \
                self.assertRaises(HTTPException) as refused:
            configured_speech("Hello.", voice="openai:coral")
        self.assertEqual(refused.exception.status_code, 503)
        self.assertIn("OPENAI_API_KEY", refused.exception.detail)

    def test_each_demo_teammate_gets_a_different_openai_voice_that_is_not_sabhas(self):
        voices = web.configured_teammate_voices({"OPENAI_API_KEY": "k"})
        self.assertEqual(set(voices), {"maya", "priya", "lee", "aarav"})
        self.assertEqual(len(set(voices.values())), 4)
        self.assertTrue(all(voice.startswith("openai:") for voice in voices.values()))
        self.assertFalse({"openai:ash", "openai:marin"} & set(voices.values()))

    def test_there_are_no_teammate_voices_without_a_key_or_when_switched_off(self):
        self.assertEqual(web.configured_teammate_voices({}), {})
        self.assertEqual(web.configured_teammate_voices({"OPENAI_API_KEY": "k", "SABHA_TEAMMATE_VOICES": "off"}), {})

    def test_elevenlabs_voices_are_used_instead_when_it_speaks_for_sabha(self):
        env = {"SABHA_TTS_PROVIDER": "elevenlabs", "ELEVENLABS_TEAMMATE_VOICE_IDS": "maya=abc", "OPENAI_API_KEY": "k"}
        self.assertEqual(web.configured_teammate_voices(env), {"maya": "abc"})

    def test_openai_teammate_voices_can_be_overridden_and_bad_ones_are_refused(self):
        voices = web.configured_teammate_voices({"OPENAI_API_KEY": "k", "OPENAI_TEAMMATE_VOICES": " Maya=sage , sam=onyx "})
        self.assertEqual((voices["maya"], voices["sam"]), ("openai:sage", "openai:onyx"))
        self.assertEqual(voices["priya"], web.configured_teammate_voices({"OPENAI_API_KEY": "k"})["priya"])
        for bad in ("maya", "=sage", "maya=", "maya=robot"):
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, "OPENAI_TEAMMATE_VOICES"):
                web.configured_teammate_voices({"OPENAI_API_KEY": "k", "OPENAI_TEAMMATE_VOICES": bad})


class SpokenLineTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.store = RoomStore(Path(directory.name) / "demo.sqlite3")
        self.spoken = []

    def speak(self, text, voice=None):
        self.spoken.append((text, voice))
        return BytesIO(b"audio")

    def client(self, voices):
        model = Model()
        return TestClient(create_demo_app(self.store, poll_seconds=0.02, voice_enabled=True, model=lambda: model,
                                          transcribe=lambda path: "", speech=self.speak, score_turn=bool,
                                          teammate_voices=voices))

    def meeting(self, client):
        run = client.post("/api/demos").json()["id"]
        joined = client.post(f"/api/demos/{run}/join", json={"name": "Alex"}).json()
        room_id, alex = joined["room_id"], joined["participant_id"]
        scope = {"demoRun": run}
        room = client.get(f"/api/rooms/{room_id}", params=scope).json()
        state = client.post(f"/api/rooms/{room_id}/start", params=scope, json={
            "mode": "facilitator", "present_ids": [person["id"] for person in room["participants"]]}).json()
        maya = next(person["id"] for person in state["participants"] if person["name"] == "Maya")
        state = client.post(f"/api/rooms/{room_id}/teammates/{maya}/turn", params=scope,
                            json={"event_id": str(uuid4())}).json()
        human = client.post(f"/api/rooms/{room_id}/messages", params=scope, json={
            "participant_id": alex, "event_id": str(uuid4()), "text": "Thanks Maya."}).json()
        by_source = {message["source"]: message["id"] for message in human["messages"]}
        return run, room_id, human, by_source

    def test_sabha_speaks_in_the_default_voice_and_a_mapped_teammate_in_theirs(self):
        with self.client({"maya": "maya-voice"}) as client:
            run, room_id, state, lines = self.meeting(client)
            url = f"/api/rooms/{room_id}/messages/%s/speech"
            sabha = client.get(url % lines["agent"], params={"demoRun": run})
            maya = client.get(url % lines["teammate"], params={"demoRun": run})
        self.assertEqual((sabha.status_code, maya.status_code), (200, 200))
        self.assertEqual(self.spoken, [("Welcome, everyone. Maya, would you like to start?", None),
                                       ("I will have the staging result by noon.", "maya-voice")])

    def test_a_teammate_without_a_voice_is_not_spoken_and_is_not_offered(self):
        with self.client({"priya": "priya-voice"}) as client:
            run, room_id, state, lines = self.meeting(client)
            ids = {person["name"]: person["id"] for person in state["participants"]}
            muted = client.get(f"/api/rooms/{room_id}/messages/{lines['teammate']}/speech", params={"demoRun": run})
        self.assertEqual(muted.status_code, 404)
        self.assertEqual(self.spoken, [])
        self.assertEqual(state["voiced_participants"], [ids["Priya"]])

    def test_people_and_unknown_lines_are_never_spoken(self):
        with self.client({"maya": "maya-voice"}) as client:
            run, room_id, state, lines = self.meeting(client)
            human = next(message["id"] for message in state["messages"] if message["source"] == "chat")
            statuses = [client.get(f"/api/rooms/{room_id}/messages/{event}/speech", params={"demoRun": run}).status_code
                        for event in (human, str(uuid4()))]
        self.assertEqual(statuses, [404, 404])
        self.assertEqual(self.spoken, [])

    def test_no_voices_are_offered_when_none_are_configured(self):
        with self.client({}) as client:
            run, room_id, state, lines = self.meeting(client)
        self.assertEqual(state["voiced_participants"], [])

    def demo(self, **options):
        model = Model()
        return TestClient(create_demo_app(self.store, poll_seconds=0.02, model=lambda: model, realtime_enabled=False,
                                          transcribe=lambda path: "", speech=self.speak, score_turn=bool, **options))

    def test_the_demo_gives_every_teammate_an_openai_voice_when_voice_is_on(self):
        with patch.dict("os.environ", {"OPENAI_API_KEY": "k"}, clear=True), self.demo(voice_enabled=True) as client:
            run, room_id, state, lines = self.meeting(client)
            client.get(f"/api/rooms/{room_id}/messages/{lines['teammate']}/speech", params={"demoRun": run})
        teammates = {person["id"] for person in state["participants"] if person.get("kind") == "teammate"}
        self.assertEqual(len(teammates), 4)
        self.assertEqual(set(state["voiced_participants"]), teammates)
        self.assertEqual(self.spoken[-1], ("I will have the staging result by noon.", "openai:coral"))

    def test_the_demo_offers_no_teammate_voices_when_voice_is_off(self):
        with patch.dict("os.environ", {"OPENAI_API_KEY": "k"}, clear=True), self.demo(voice_enabled=False) as client:
            run = client.post("/api/demos").json()["id"]
            joined = client.post(f"/api/demos/{run}/join", json={"name": "Alex"}).json()
            state = client.get(f"/api/rooms/{joined['room_id']}", params={"demoRun": run}).json()
        self.assertEqual(state["voiced_participants"], [])


if __name__ == "__main__":
    unittest.main()
