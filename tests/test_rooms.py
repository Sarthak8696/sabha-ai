"""Verify the model-driven room API with scripted provider replies."""

import asyncio
import json
import tempfile
import unittest
import wave
from email.parser import BytesParser
from email.policy import default
from io import BufferedReader, BytesIO
from pathlib import Path
from threading import Event
from unittest.mock import Mock, patch
from urllib.error import HTTPError
from uuid import uuid4

try:
    from fastapi.testclient import TestClient
except ImportError:
    TestClient = None

from sabha.storage.rooms import RoomStore


def tool_call(name, **arguments):
    return {"tool_calls": [{"id": name, "type": "function", "function": {
        "name": name, "arguments": json.dumps(arguments),
    }}]}


class ScriptedModel:
    def __init__(self, *replies):
        self.replies = iter(replies)

    def reply(self, messages, tools):
        reply = next(self.replies)
        if callable(reply):
            return reply(messages, tools)
        return {"content": reply} if isinstance(reply, str) else reply


@unittest.skipIf(TestClient is None, "Install the browser dependencies to run room API tests")
class RoomTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = RoomStore(Path(self.temp.name) / "room.sqlite3")

    def client(self, model, **options):
        from sabha.web import create_app

        return TestClient(create_app(self.store, model=lambda: model, **options))

    def say(self, client, room, text, *, speaker=0, event_id=None):
        response = client.post(f"/api/rooms/{room['id']}/messages", json={
            "participant_id": room["participants"][speaker]["id"],
            "event_id": event_id or str(uuid4()), "text": text,
        })
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def test_browser_revalidates_pages_and_unversioned_assets(self):
        with self.client(ScriptedModel()) as client:
            for path in ("/", "/admin", "/assets/brand.css", "/assets/icons.svg"):
                with self.subTest(path=path):
                    response = client.get(path)
                    self.assertEqual(response.status_code, 200)
                    self.assertEqual(response.headers["cache-control"], "no-cache")
                    if path.startswith("/assets/"):
                        cached = client.get(path, headers={"If-None-Match": response.headers["etag"]})
                        self.assertEqual(cached.status_code, 304)
                        self.assertEqual(cached.headers["cache-control"], "no-cache")

    def test_facilitator_starts_first_and_uses_confirmed_attendance(self):
        events = []

        def open_meeting(messages, tools):
            events.append(messages[-1]["content"])
            return {"content": "Welcome. Lee, whenever you are ready."}

        with self.client(ScriptedModel(open_meeting)) as client:
            room = client.post("/api/rooms").json()
            path = f"/api/rooms/{room['id']}"
            present = [room["participants"][1]["id"]]
            start = {"mode": "facilitator", "present_ids": present}
            result = client.post(path + "/start", json=start).json()
            self.assertEqual(result["standup"]["remaining"], ["Lee"])
            self.assertEqual(len(result["messages"]), 1)
            self.assertEqual(result["messages"][0]["source"], "agent")
            self.assertEqual(result["messages"][0]["body"], "Welcome. Lee, whenever you are ready.")
            self.assertIn("Lee is first", events[0])
            self.assertNotIn("Priya", events[0])
            # Starting again is a no-op: the script has no second reply to give.
            self.assertEqual(result, client.post(path + "/start", json=start).json())

    def test_facilitator_moves_on_without_repeating_updates_and_resumes_missing_updates(self):
        model = ScriptedModel(
            "Welcome, everyone. Priya, you first.",
            "Priya seems to be away. Lee, can you go?",
            "Nobody has answered. I will wait here.",
            tool_call("standup_update", update="Finished the deploy checks"), "Thanks Priya. Lee, you are next.",
            tool_call("standup_update", update="Reviewed migration"), "That is the whole round. Good work.",
        )
        with self.client(model) as client:
            room = client.post("/api/rooms").json()
            path = f"/api/rooms/{room['id']}"
            state = client.post(path + "/start", json={"mode": "facilitator", "present_ids": [
                person["id"] for person in room["participants"]]}).json()
            self.assertEqual(state["messages"][-1]["body"], "Welcome, everyone. Priya, you first.")

            def quiet(position):
                return client.post(path + "/silence", json={"after_position": position}).json()

            state = quiet(1)
            self.assertEqual(quiet(1), state)
            self.assertEqual(state["standup"]["remaining"], ["Lee", "Priya"])
            self.assertEqual(state["messages"][-1]["body"], "Priya seems to be away. Lee, can you go?")
            state = quiet(2)
            self.assertTrue(state["standup"]["active"] and state["standup"]["waiting"])
            self.assertEqual(state["messages"][-1]["body"], "Nobody has answered. I will wait here.")
            self.assertEqual(quiet(3), state)
            state = self.say(client, room, "I finished the deploy checks.")
            self.assertEqual(state["standup"]["remaining"], ["Lee"])
            self.assertEqual(state["messages"][-1]["body"], "Thanks Priya. Lee, you are next.")
            final = self.say(client, room, "I reviewed the migration.", speaker=1)
            self.assertFalse(final["standup"]["active"])
            self.assertEqual(final["standup"]["remaining"], [])
            self.assertEqual(len(final["standup"]["updates"]), 2)
            self.assertEqual(final["messages"][-1]["body"], "That is the whole round. Good work.")

    def test_standup_blocker_is_saved_as_a_note_with_its_transcript_event(self):
        model = ScriptedModel("Priya, go ahead.", tool_call("standup_update", update="Preparing test build",
                                                           blocker="Waiting on sample credentials"), "Noted.")
        with self.client(model) as client:
            room = client.post("/api/rooms").json()
            path = f"/api/rooms/{room['id']}"
            client.post(path + "/start", json={"mode": "facilitator", "present_ids": [room["participants"][0]["id"]]})
            event_id = str(uuid4())
            result = self.say(client, room, "I’m waiting on sample credentials.", event_id=event_id)
            self.assertEqual(result["standup"]["updates"][0]["blocker_event_id"], event_id)
            self.assertEqual(result["notes"], [{"event_id": event_id, "kind": "blocker",
                                                 "body": "Waiting on sample credentials"}])
            self.assertEqual(result["messages"][-1]["body"], "Noted.")
            self.assertEqual(self.say(client, room, "I’m waiting on sample credentials.", event_id=event_id), result)

    def test_structured_facilitator_extracts_update_and_preserves_direct_requests(self):
        model = ScriptedModel("Priya, go ahead.",
                              tool_call("save_meeting_note", kind="note", body="Run smoke tests Friday"),
                              "Saved. Lee, your turn.",
                              tool_call("standup_update", update="Checked the deploy", blocker="waiting on staging credentials"),
                              "Lee, you’re up.")
        with self.client(model) as client:
            room = client.post("/api/rooms").json()
            client.post(f"/api/rooms/{room['id']}/start", json={"mode": "facilitator",
                        "present_ids": [person["id"] for person in room["participants"]]}).raise_for_status()
            state = self.say(client, room, "Sabha, note that we need to run smoke tests Friday.")
            self.assertEqual(state["standup"]["remaining"], ["Priya", "Lee"])
            self.assertTrue(state["standup"]["held_for_update"])
            self.assertEqual(state["messages"][-1]["body"], "I’ve saved that.")
            pause = client.post(f"/api/rooms/{room['id']}/silence", json={"after_position": state["messages"][-1]["position"]})
            self.assertEqual(pause.json(), state)
            event_id = str(uuid4())
            state = self.say(client, room, "I checked the deploy and I’m waiting on staging credentials.",
                             event_id=event_id)
            self.assertEqual(state["standup"]["remaining"], ["Lee"])
            self.assertNotIn("held_for_update", state["standup"])
            self.assertEqual(state["messages"][-1]["body"], "Lee, you’re up.")
            self.assertIn({"event_id": event_id, "kind": "blocker", "body": "waiting on staging credentials"},
                          state["notes"])

    def test_meeting_speech_starts_before_generation_finishes_and_saves_the_reply(self):
        first_clip = Event()
        model = ScriptedModel(tool_call("speak_to_meeting"),
                              tool_call("save_meeting_note", kind="blocker", body="Staging access"), "Saved.")

        def stream(*_):
            yield '{"sentences":["Check staging first."'
            self.assertTrue(first_clip.wait(5), "Synthesis must start before the model finishes")
            yield ',"Then verify the rollback plan."]}'

        def speech(text):
            if text == "Check staging first.":
                first_clip.set()
            return BytesIO(b"fake MP3")

        model.stream_structured = stream
        with self.client(model, speech=speech) as client:
            room = client.post("/api/rooms").json()
            path = f"/api/rooms/{room['id']}"
            person = room["participants"][0]["id"]
            request = {"participant_id": person, "event_id": str(uuid4()), "text": "Sabha, what should we check?"}
            result = client.post(path + "/messages", json=request, headers={"Accept": "application/x-ndjson"})
            events = [json.loads(line) for line in result.iter_lines()]
            self.assertEqual(sum(event["type"] == "audio" for event in events), 2)
            reply = next(event for event in events if event["type"] == "reply")
            self.assertTrue(reply["streamed"])
            self.assertEqual(reply["reply"]["room"]["messages"][-1]["body"], "Check staging first. Then verify the rollback plan.")
            self.assertEqual(client.post(path + "/messages", json=request).json(), reply["reply"]["room"])
            recorded = self.say(client, room, "Sabha, please note that staging access is blocked.")
            self.assertEqual(recorded["notes"][-1]["body"], "Staging access")

    def test_note_and_current_speaker_survive_an_upstream_confirmation_failure(self):
        def provider_failure(messages, tools):
            raise HTTPError("https://provider.example.test", 503, "Unavailable", {}, None)

        model = ScriptedModel("addressed", tool_call("save_meeting_note", kind="blocker", body="Staging access"),
                              provider_failure)
        with self.client(model) as client:
            room = client.post("/api/rooms").json()
            client.post(f"/api/rooms/{room['id']}/start", json={"mode": "facilitator", "present_ids": [
                person["id"] for person in room["participants"]],
            }).raise_for_status()
            state = self.say(client, room, "Sabha, please note that staging access is blocked.")
            self.assertEqual(state["notes"][-1]["body"], "Staging access")
            self.assertEqual(state["messages"][-1]["body"], "I’ve saved that.")
            self.assertEqual(state["standup"]["remaining"], ["Priya", "Lee"])
            self.assertTrue(state["standup"]["held_for_update"])

    def test_long_wav_is_transcribed_in_parts_but_recorded_as_one_turn(self):
        data = BytesIO()
        with wave.open(data, "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(16000)
            wav.writeframes(bytes(16000 * 2 * 140))
        calls = []

        def transcribe(path):
            with wave.open(str(path), "rb") as segment:
                calls.append(segment.getnframes() // 16000)
            return f"Part {len(calls)}. " + "Still speaking. " * 200

        with self.client(ScriptedModel("[silent]"), transcribe=transcribe) as client:
            room = client.post("/api/rooms").json()
            response = client.post(f"/api/rooms/{room['id']}/audio", params={
                "participant_id": room["participants"][0]["id"], "event_id": str(uuid4()),
            }, content=data.getvalue(), headers={"content-type": "audio/wav"})
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(calls, [60, 60, 20])
            self.assertIn("transcribe;dur=", response.headers["Server-Timing"])
            self.assertIn("tools_and_reply;dur=", response.headers["Server-Timing"])
            self.assertIn("meeting;dur=", response.headers["Server-Timing"])
            messages = response.json()["messages"]
            self.assertEqual(len(messages), 1)
            self.assertIn("Part 3.", messages[0]["body"])
            self.assertGreater(len(messages[0]["body"]), 4000)

    def test_elevenlabs_provider_requests_streaming_speech(self):
        from sabha.web import configured_speech

        with patch.dict("os.environ", {"SABHA_TTS_PROVIDER": "elevenlabs", "ELEVENLABS_API_KEY": "test-key",
                                       "ELEVENLABS_VOICE_ID": "test-voice"}, clear=True):
            with patch("sabha.providers.speech.urlopen") as request:
                self.assertIs(configured_speech("Lee, you’re up."), request.return_value)
                sent = request.call_args.args[0]
                self.assertIn("/text-to-speech/test-voice/stream", sent.full_url)
                self.assertEqual(json.loads(sent.data)["model_id"], "eleven_flash_v2_5")

    def test_sarvam_speech_sends_conversation_voice_settings(self):
        from sabha.web import configured_speech

        with patch.dict("os.environ", {"SARVAM_API_KEY": "fixture-key", "SARVAM_TTS_PACE": "0.95",
                                       "SARVAM_TTS_TEMPERATURE": "0.7", "SARVAM_SPEAKER": "simran_enhi_companion",
                                       "SARVAM_LANGUAGE": "hi-IN"}, clear=True), patch("sabha.providers.speech.urlopen") as upstream:
            self.assertIs(configured_speech("Priya, what’s blocking checkout?"), upstream.return_value)
            sent = upstream.call_args.args[0]
            self.assertTrue(sent.full_url.endswith("/text-to-speech/stream"))
            self.assertEqual(json.loads(sent.data), {
                "text": "Priya, what’s blocking checkout?", "model": "bulbul:v4-flash",
                "speaker": "simran_enhi_companion", "language_code": "hi-IN", "output_audio_codec": "mp3",
                "pace": 0.95, "temperature": 0.7,
            })

    def test_bad_sarvam_speech_settings_fail_before_synthesis(self):
        from fastapi import HTTPException

        from sabha.web import configured_speech

        for name, value in (("SARVAM_TTS_PACE", "fast"), ("SARVAM_TTS_TEMPERATURE", "1.5"),
                            ("SARVAM_TTS_PACE", "nan")):
            with self.subTest(name=name, value=value), patch.dict(
                "os.environ", {"SARVAM_API_KEY": "fixture-key", name: value}, clear=True,
            ), patch("sabha.providers.speech.urlopen") as upstream:
                with self.assertRaises(HTTPException) as error:
                    configured_speech("Priya, you’re up.")
                self.assertEqual(error.exception.status_code, 503)
                self.assertIn(name, error.exception.detail)
                upstream.assert_not_called()

    def test_sarvam_defaults_handle_a_long_update_and_spoken_handoff_with_one_key(self):
        from sabha.web import create_app

        recording = BytesIO()
        with wave.open(recording, "wb") as wav:
            wav.setparams((1, 2, 16_000, 0, "NONE", "not compressed"))
            wav.writeframes(bytes(16_000 * 2 * 65))
        seconds = []

        def speech_request(request, *, timeout):
            self.assertEqual(request.get_header("Api-subscription-key"), "fixture-key")
            if request.full_url.endswith("/speech-to-text"):
                mime = b"Content-Type: " + request.get_header("Content-type").encode() + b"\r\n\r\n"
                form = BytesParser(policy=default).parsebytes(mime + request.data)
                fields = {part.get_param("name", header="content-disposition"): part.get_payload(decode=True)
                          for part in form.iter_parts()}
                self.assertEqual(fields["model"], b"saaras:v4")
                self.assertEqual(fields["mode"], b"transcribe")
                self.assertEqual(fields["language_code"], b"unknown")
                self.assertIn("Sabha AI", json.loads(fields["keyterms"]))
                with wave.open(BytesIO(fields["file"]), "rb") as wav:
                    seconds.append(wav.getnframes() // wav.getframerate())
                return BytesIO(json.dumps({"transcript": f"Part {len(seconds)}."}).encode())
            self.assertEqual(request.full_url, "https://api.sarvam.ai/text-to-speech/stream")
            fields = json.loads(request.data)
            self.assertEqual(fields["model"], "bulbul:v4-flash")
            self.assertEqual(fields["speaker"], "zarina_en_conversation")
            self.assertEqual(fields["pace"], 1.0)
            self.assertEqual(fields["temperature"], 0.6)
            return BufferedReader(BytesIO(b"fictional MP3"))

        def completion(message):
            return {"choices": [{"message": message}]}

        update = tool_call("standup_update", update="Reviewed the test project.", blocker="an unsupported obstacle")
        update["tool_calls"][0]["id"] = "call-1"
        chat_replies = [completion({"content": "Priya, whenever you are ready."}), completion(update),
                        completion({"content": "Thanks. Lee, your turn."})]
        with patch.dict("os.environ", {"SARVAM_API_KEY": "fixture-key"}, clear=True), patch(
            "sabha.providers.speech.urlopen", side_effect=speech_request,
        ), patch("sabha.providers.chat.request_json", side_effect=chat_replies) as chat, \
                TestClient(create_app(self.store)) as client:
            room = client.post("/api/rooms").json()
            url = f"/api/rooms/{room['id']}"
            people = [person["id"] for person in room["participants"]]
            client.post(url + "/start", json={"mode": "facilitator", "present_ids": people}).raise_for_status()
            result = client.post(url + "/audio", headers={"content-type": "audio/wav"},
                                 params={"participant_id": people[0], "event_id": str(uuid4())},
                                 content=recording.getvalue()).raise_for_status().json()
            self.assertEqual(seconds, [30, 30, 5])
            self.assertEqual(result["messages"][-2]["body"], "Part 1.\nPart 2.\nPart 3.")
            self.assertEqual(result["standup"]["updates"][0]["blocker"], "")
            self.assertEqual(result["notes"], [])
            handoff = result["messages"][-1]
            self.assertEqual(handoff["body"], "Thanks. Lee, your turn.")
            self.assertEqual(client.get(url + f"/messages/{handoff['id']}/speech").content, b"fictional MP3")
            self.assertEqual(chat.call_count, 3)
            endpoint, headers, request = chat.call_args.args
            self.assertEqual(endpoint, "https://api.sarvam.ai/v1/chat/completions")
            self.assertEqual(headers, {"api-subscription-key": "fixture-key"})
            self.assertEqual(request["model"], "sarvam-105b-conversations")
            self.assertIn("standup_update", [tool["function"]["name"] for tool in request["tools"]])
            self.assertEqual(request["messages"][0]["role"], "system")
            self.assertIn("scrum master", request["messages"][0]["content"])

    def test_openai_transcription_override_is_independent(self):
        from sabha.web import configured_model, configured_transcriber

        with patch.dict("os.environ", {"SABHA_STT_PROVIDER": "openai", "OPENAI_API_KEY": "fixture-openai",
                                       "SARVAM_API_KEY": "fixture-sarvam"}, clear=True), patch(
            "sabha.web.OpenAIVoice",
        ) as openai:
            path = Path("update.wav")
            self.assertIs(configured_transcriber(path), openai.return_value.transcribe.return_value)
            openai.assert_called_once_with("fixture-openai")
            self.assertEqual(configured_model().model, "sarvam-105b-conversations")

    def test_end_of_turn_probe_validates_wav_and_passes_pcm_to_model(self):
        samples = bytes(32000)
        data = BytesIO()
        with wave.open(data, "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(16000)
            wav.writeframes(samples)

        def score_turn(pcm):
            self.assertEqual(pcm, samples)
            return True

        with self.client(ScriptedModel(), score_turn=score_turn) as client:
            path = "/api/voice/end-of-turn"
            headers = {"content-type": "audio/wav"}
            self.assertEqual(client.post(path, content=data.getvalue(), headers=headers).json(), {"complete": True})
            self.assertEqual(client.post(path, content=bytes(256045), headers=headers).status_code, 413)
            self.assertEqual(client.post(path, content=b"bad wav", headers=headers).status_code, 422)

    def test_browser_can_read_missing_or_rejected_speech_credentials(self):
        with patch.dict("os.environ", {}, clear=True), self.client(
            ScriptedModel("Priya, whenever you are ready."),
        ) as client:
            room = client.post("/api/rooms").json()
            path = f"/api/rooms/{room['id']}"
            started = client.post(path + "/start", json={
                "mode": "facilitator", "present_ids": [room["participants"][0]["id"]],
            }).json()
            speech_url = path + f"/messages/{started['messages'][0]['id']}/speech"
            missing = client.get(speech_url)
            self.assertEqual(missing.status_code, 503)
            self.assertIn("SARVAM_API_KEY", missing.json()["detail"])
            with patch.dict("os.environ", {"SARVAM_API_KEY": "fake"}), patch(
                "sabha.providers.speech.urlopen", side_effect=HTTPError("", 401, "", {}, BytesIO(b"private detail")),
            ):
                rejected = client.get(speech_url)
            self.assertEqual(rejected.status_code, 502)
            self.assertIn("rejected the API credentials", rejected.json()["detail"])
            self.assertNotIn("private detail", rejected.text)

    def test_transcribe_mode_saves_notes_without_public_replies_or_standup(self):
        def save(_, tools):
            self.assertNotIn("standup_start", {tool["function"]["name"] for tool in tools})
            return tool_call("save_meeting_note", kind="blocker", body="The API is waiting on access.")

        with self.client(ScriptedModel(save, "I saved the note.")) as client:
            room = client.post("/api/rooms").json()
            path = f"/api/rooms/{room['id']}"
            started = client.post(path + "/start", json={"mode": "transcribe", "present_ids": [
                room["participants"][0]["id"]]}).json()
            self.assertEqual(started["messages"], [])
            transcript = self.say(client, room, "The API is blocked on access.")
            self.assertEqual(len(transcript["messages"]), 1)
            self.assertIsNone(transcript["standup"])
            self.assertEqual(transcript["notes"][0]["kind"], "blocker")
            self.assertEqual(transcript, client.post(path + "/silence", json={"after_position": 1}).json())

    def test_model_handles_wake_followup_and_notes_outside_standup(self):
        def follow_up(messages, tools):
            memory = json.loads(messages[1]["content"].split("\n", 1)[1])
            self.assertEqual(memory["recent_transcript"][-1]["source"], "agent")
            self.assertIn("open conversation", messages[0]["content"])
            return {"content": "Yes, what would you like me to note?"}

        def save(messages, tools):
            self.assertIn("staging credentials", json.dumps(messages))
            return tool_call("save_meeting_note", kind="blocker", body="Waiting on staging credentials.")

        model = ScriptedModel("[silent]", "I’m listening.", follow_up, save, "I saved the blocker.")
        with self.client(model) as client:
            room = client.post("/api/rooms").json()
            path = f"/api/rooms/{room['id']}"
            self.assertEqual(len(self.say(client, room, "The deploy is waiting on staging credentials.")["messages"]), 1)
            self.assertEqual(self.say(client, room, "Sabha?")["messages"][-1]["body"], "I’m listening.")
            reply = self.say(client, room, "Can you note something down?")
            self.assertEqual(reply["messages"][-1]["body"], "Yes, what would you like me to note?")
            event_id = str(uuid4())
            result = self.say(client, room, "That blocker about the credentials.", event_id=event_id)
            self.assertIsNone(result["standup"])
            self.assertEqual(result["notes"], [{"event_id": event_id, "kind": "blocker",
                                                "body": "Waiting on staging credentials."}])
            self.assertEqual(result["messages"][-1]["body"], "I saved the blocker.")
            self.assertEqual(result, self.say(client, room, "That blocker about the credentials.", event_id=event_id))
            self.assertEqual(result, client.get(path).json())

    def test_scratchpad_is_readable_by_the_agent_and_private_to_the_room(self):
        def read_result(messages, _):
            result = json.loads(messages[-1]["content"])
            self.assertEqual(result["body"], "Use test environment Aurora.")
            return {"content": "We agreed to use Aurora."}

        def other_room_result(messages, _):
            self.assertFalse(json.loads(messages[-1]["content"])["found"])
            return {"content": "I don’t have an environment recorded here."}

        model = ScriptedModel(
            tool_call("write_scratchpad", title="environment", body="Use test environment Aurora."),
            "I’ll remember that.", tool_call("read_scratchpad", title="environment"), read_result,
            tool_call("read_scratchpad", title="environment"), other_room_result,
        )
        with self.client(model) as client:
            room = client.post("/api/rooms").json()
            result = self.say(client, room, "Sabha AI, remember that the test environment is called Aurora.")
            self.assertEqual(len(result["messages"]), 2)
            self.assertEqual(result["notes"], [])
            self.assertNotIn("scratchpad", result)
            result = self.say(client, room, "Sabha AI, what environment did we agree to use?")
            self.assertEqual(result["messages"][-1]["body"], "We agreed to use Aurora.")
            other = client.post("/api/rooms").json()
            self.assertNotIn("Aurora", json.dumps(self.say(client, other, "Sabha AI, which environment?")))

    def test_only_saved_sabha_replies_can_be_streamed_as_speech(self):
        spoken = []

        def speech(text):
            spoken.append(text)
            return BufferedReader(BytesIO(b"audio"))

        model = ScriptedModel(tool_call("standup_start"), "Priya, please share your update.")
        with self.client(model, speech=speech) as client:
            room = client.post("/api/rooms").json()
            path = f"/api/rooms/{room['id']}/messages"
            result = self.say(client, room, "Sabha AI, run the standup.")
            human, agent = result["messages"]
            self.assertEqual(agent["speaker"], "Sabha AI")
            self.assertEqual(client.get(f"{path}/{human['id']}/speech").status_code, 404)
            audio = client.get(f"{path}/{agent['id']}/speech")
            self.assertEqual(audio.headers["content-type"], "audio/mpeg")
            self.assertIn("tts_headers;dur=", audio.headers["Server-Timing"])
            self.assertEqual(audio.content, b"audio")
            self.assertEqual(spoken, [agent["body"]])

    def test_cancelled_playback_closes_the_upstream_speech_stream(self):
        from starlette.requests import ClientDisconnect

        from sabha.web import SpeechStream

        audio = BytesIO(b"fictional audio")
        response = SpeechStream(audio, {})

        async def receive():
            return {"type": "http.disconnect"}

        async def send(event):
            if event["type"] == "http.response.body":
                raise OSError("The listener stopped playback")

        with self.assertRaises(ClientDisconnect):
            asyncio.run(response({"type": "http", "asgi": {"spec_version": "2.4"}}, receive, send))
        self.assertTrue(audio.closed)

    def test_model_starts_from_spoken_request_and_tools_keep_standup_state(self):
        def complete(messages, _):
            self.assertTrue(json.loads(messages[-1]["content"])["complete"])
            return {"content": "That wraps up the standup."}

        model = ScriptedModel(
            "[silent]", tool_call("standup_start"), "Priya, go ahead.",
            tool_call("standup_update", update="Tested deploy", blocker="Access"), "Lee, you are next.",
            tool_call("standup_update", update="Reviewed migration", blocker="No blockers."), complete,
        )
        phrase = "Shall we get everyone’s updates rolling now, Sabha AI?"
        with self.client(model, transcribe=lambda _: phrase) as client:
            room = client.post("/api/rooms").json()
            room_url = f"/api/rooms/{room['id']}"
            priya = room["participants"][0]["id"]

            self.assertEqual(client.get("/").status_code, 200)
            self.assertEqual(len(self.say(client, room, 'She said “Sabha, run the standup.”')["messages"]), 1)
            audio = client.post(room_url + "/audio", params={"participant_id": priya, "event_id": str(uuid4())},
                                content=b"recording", headers={"content-type": "audio/webm;codecs=opus"})
            self.assertEqual(audio.status_code, 200, audio.text)
            self.assertTrue(audio.json()["standup"]["active"])
            self.assertEqual(audio.json()["messages"][1]["source"], "microphone")
            self.assertEqual(audio.json()["messages"][1]["body"], phrase)
            event = str(uuid4())
            result = self.say(client, room, "Blocked on access", event_id=event)
            self.assertEqual(result["standup"]["remaining"], ["Lee"])
            self.assertEqual(self.say(client, room, "Blocked on access", event_id=event), result)
            final = self.say(client, room, "No blockers", speaker=1)
            self.assertFalse(final["standup"]["active"])
            self.assertEqual(final["standup"]["updates"][0]["blocker"], "Access")
            self.assertEqual(final["standup"]["updates"][1]["blocker"], "")
            self.assertEqual(final["messages"][-1]["body"], "That wraps up the standup.")
            self.assertEqual(final, client.get(room_url).json())
            self.assertEqual([row["position"] for row in final["messages"]], list(range(1, 8)))

    def test_room_cannot_use_another_rooms_participant(self):
        with self.client(ScriptedModel()) as client:
            first = client.post("/api/rooms").json()
            second = client.post("/api/rooms").json()
            response = client.post(f"/api/rooms/{first['id']}/messages", json={
                "participant_id": second["participants"][0]["id"],
                "event_id": str(uuid4()), "text": "Sabha AI, run the standup.",
            })
            self.assertEqual(response.status_code, 404)
            self.assertEqual(client.get(f"/api/rooms/{first['id']}").json()["messages"], [])
