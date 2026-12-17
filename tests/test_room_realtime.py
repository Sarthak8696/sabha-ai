"""Live voice in the demo meeting room: Sabha AI runs the standup by voice, through the same tools the text room uses."""

import json
import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from sabha.demo import create_demo_app
from sabha.storage.rooms import RoomStore

OFFER = ("v=0\r\no=- 1 1 IN IP4 127.0.0.1\r\ns=-\r\nt=0 0\r\n"
         "m=audio 9 UDP/TLS/RTP/SAVPF 111\r\nc=IN IP4 0.0.0.0\r\n")
ANSWER = "v=0\r\no=- 2 2 IN IP4 127.0.0.1\r\ns=-\r\nt=0 0\r\n"
SDP = {"Content-Type": "application/sdp"}


class Teammates:
    """Every teammate has one short line to say. Sabha AI is never asked: the live model is the facilitator."""

    def __init__(self):
        self.calls = []

    def reply(self, messages, tools):
        system = messages[0]["content"]
        who = system.split(",", 1)[0][len("You are "):]
        self.calls.append(who)
        return {"content": f"This is {who}. Finished my part and nothing is blocking me."}


class RoomRealtimeTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.store = RoomStore(Path(directory.name) / "demo.sqlite3")
        self.model = Teammates()
        self.sessions = []

    def open_call(self, sdp, session, identity):
        self.sessions.append({"sdp": sdp, "session": session, "identity": identity})
        return ANSWER, "rtc_room"

    def client(self, **options):
        options = {"voice_enabled": True, "realtime_enabled": True, **options}
        return TestClient(create_demo_app(
            self.store, poll_seconds=0.02, model=lambda: self.model, realtime_call=self.open_call,
            realtime_hangup=lambda call_id: None, transcribe=lambda path: "", speech=lambda text: BytesIO(b"audio"),
            score_turn=bool, **options))

    def new_run(self, client, name="Alex"):
        run = client.post("/api/demos").json()["id"]
        joined = client.post(f"/api/demos/{run}/join", json={"name": name}).json()
        return run, joined["room_id"], joined["participant_id"]

    def room(self, client, run, room_id):
        return client.get(f"/api/rooms/{room_id}", params={"demoRun": run}).json()

    def call(self, client, run, person, content=OFFER):
        return client.post(f"/api/demos/{run}/room-live", params={"participant_id": person}, content=content, headers=SDP)

    def live(self, client, run, path, **body):
        return client.post(f"/api/demos/{run}/room-live/{path}", json=body)

    def tool(self, client, run, tool_name, /, **arguments):
        return client.post(f"/api/demos/{run}/room-live/tools/{tool_name}", json={"arguments": arguments})

    def present(self, client, run, room_id):
        return [person["id"] for person in self.room(client, run, room_id)["participants"]]

    def started(self, client):
        """A run with the call connected and the standup open, so Maya has the floor."""
        run, room_id, alex = self.new_run(client)
        self.assertEqual(self.call(client, run, alex).status_code, 200)
        opened = self.live(client, run, "open", present_ids=self.present(client, run, room_id))
        self.assertEqual(opened.status_code, 200, opened.text)
        return run, room_id, alex, opened.json()

    def say(self, client, run, person, text, source="microphone"):
        event_id = str(uuid4())
        response = self.live(client, run, "lines", participant_id=person, event_id=event_id, text=text, source=source)
        self.assertEqual(response.status_code, 200, response.text)
        return event_id

    def teammate(self, client, run, room_id, name):
        person = next(p for p in self.room(client, run, room_id)["participants"] if p["name"] == name)
        return client.post(f"/api/demos/{run}/room-live/teammates/{person['id']}/line", json={"event_id": str(uuid4())})

    # ---- the handshake

    def test_the_call_runs_the_room_facilitator_with_the_rooms_own_tools(self):
        with self.client() as client:
            run, room_id, alex = self.new_run(client)
            answer = self.call(client, run, alex)
        self.assertEqual(answer.status_code, 200, answer.text)
        self.assertEqual(answer.text, ANSWER)
        self.assertEqual(answer.headers["X-Sabha-Realtime-Seconds"], "300")
        session = self.sessions[0]["session"]
        self.assertEqual(session["model"], "gpt-realtime-2.1")
        names = {tool["name"] for tool in session["tools"]}
        self.assertTrue({"standup_update", "standup_end", "save_meeting_note", "write_scratchpad", "read_scratchpad",
                         "give_floor", "jira_create_issue", "gitlab_create_issue"} <= names, names)
        self.assertTrue(all(tool["type"] == "function" and "parameters" in tool for tool in session["tools"]))
        text = session["instructions"]
        self.assertIn("Sabha AI", text)
        self.assertIn("Alex", text)                      # who is on the microphone
        self.assertIn("Maya (", text)                    # who is in the room
        self.assertNotIn("[silent]", text)               # nobody can write a marker when they are speaking
        self.assertIn("Say nothing at all when people are talking to each other", text)
        self.assertIn("Call give_floor with that teammate's name and say nothing.", text)
        self.assertNotIn("exactly silence", text)        # a model that speaks would read the replacement out
        self.assertIn("Standup: not running", text)
        self.assertEqual(len(self.sessions[0]["identity"]), 32)

    def test_only_a_person_in_a_facilitated_meeting_can_call(self):
        with self.client() as client:
            run, room_id, alex = self.new_run(client)
            maya = self.present(client, run, room_id)[0]
            self.assertEqual(self.call(client, run, maya).status_code, 404)             # a teammate is not on the phone
            self.assertEqual(self.call(client, run, str(uuid4())).status_code, 404)
            self.assertEqual(self.call(client, run, alex, content="hello").status_code, 422)
            client.post(f"/api/rooms/{room_id}/start", params={"demoRun": run},
                        json={"mode": "transcribe", "present_ids": [alex]})
            self.assertEqual(self.call(client, run, alex).status_code, 409)             # Sabha is silent in this mode
        with self.client(realtime_enabled=False) as client:
            run, _, alex = self.new_run(client)
            self.assertEqual(self.call(client, run, alex).status_code, 503)
        self.assertEqual(self.sessions, [])

    def test_a_room_call_draws_on_the_same_session_and_daily_limits_as_ask(self):
        with patch.dict("os.environ", {"SABHA_REALTIME_SESSIONS_PER_RUN": "2", "SABHA_DEMO_VOICE_DAILY_LIMIT": "40"}):
            with self.client() as client:
                run, room_id, alex = self.new_run(client)
                self.assertEqual(self.call(client, run, alex).status_code, 200)                      # 25 units
                ask = client.post(f"/api/demos/{run}/realtime", content=OFFER, headers=SDP)
                self.assertEqual(ask.status_code, 200)                                              # 10 units
                over = self.call(client, run, alex)
                self.assertEqual(over.status_code, 429)
                self.assertEqual(over.headers["X-Sabha-Limit"], "run")                              # both used the run's sessions
                other, _, other_alex = self.new_run(client)
                self.assertEqual(self.call(client, other, other_alex).status_code, 429)             # 35 of 40 units are gone
                self.assertIn("today’s voice limit", self.call(client, other, other_alex).json()["detail"])

    # ---- opening the meeting

    def test_opening_starts_the_standup_without_a_model_and_a_second_open_resumes_it(self):
        with self.client() as client:
            run, room_id, alex, opened = self.started(client)
            room = self.room(client, run, room_id)
            self.assertEqual(room["meeting"]["mode"], "facilitator")
            self.assertEqual(room["standup"]["remaining"][0], "Maya")
            self.assertEqual(room["messages"], [])                                                  # the live model speaks, not the server
            self.assertIn("meeting_started", opened["event"])
            self.assertIn("Maya", opened["event"])
            again = self.live(client, run, "open", present_ids=self.present(client, run, room_id)).json()
            self.assertIn("call_resumed", again["event"])
            self.assertIn("Maya", again["event"])
            self.assertEqual(self.room(client, run, room_id)["standup"]["remaining"][0], "Maya")    # not restarted
        self.assertEqual(self.model.calls, [])

    def test_the_browser_cannot_use_the_room_without_a_live_call(self):
        with self.client() as client:
            run, room_id, alex = self.new_run(client)
            body = {"participant_id": alex, "event_id": str(uuid4()), "text": "Hello", "source": "microphone"}
            self.assertEqual(self.live(client, run, "open", present_ids=[alex]).status_code, 409)
            self.assertEqual(self.live(client, run, "lines", **body).status_code, 409)
            self.assertEqual(self.tool(client, run, "standup_end").status_code, 409)
            self.assertEqual(self.live(client, run, "silence", after_position=0).status_code, 409)
            self.assertEqual(self.room(client, run, room_id)["messages"], [])
            self.call(client, run, alex)
            with patch("sabha.realtime_voice.now", return_value=10 ** 12):                          # long after it ended
                self.assertEqual(self.live(client, run, "lines", **body).status_code, 409)
            self.assertEqual(self.live(client, run, "lines", **body).status_code, 200)

    # ---- what was said

    def test_lines_are_recorded_once_and_only_as_who_said_them(self):
        with self.client() as client:
            run, room_id, alex, _ = self.started(client)
            first = self.say(client, run, alex, "  I finished the retry logic.  ")
            self.live(client, run, "lines", participant_id=alex, event_id=first, text="I finished the retry logic.", source="microphone")
            self.live(client, run, "lines", participant_id=None, event_id=str(uuid4()), text="Thanks, Alex.", source="agent")
            self.say(client, run, alex, "Typed instead.", source="chat")
            messages = self.room(client, run, room_id)["messages"]
            self.assertEqual([(m["speaker"], m["source"], m["body"]) for m in messages], [
                ("Alex", "microphone", "I finished the retry logic."), ("Sabha AI", "agent", "Thanks, Alex."),
                ("Alex", "chat", "Typed instead.")])
            maya = self.present(client, run, room_id)[0]
            body = {"event_id": str(uuid4()), "text": "x", "source": "microphone"}
            self.assertEqual(self.live(client, run, "lines", participant_id=maya, **body).status_code, 422)   # not for a teammate
            self.assertEqual(self.live(client, run, "lines", participant_id=str(uuid4()), **body).status_code, 404)
            for bad in ({"text": ""}, {"text": "   "}, {"text": "x" * 4001}, {"source": "teammate"}, {"source": "agent", "participant_id": alex}):
                payload = {"participant_id": alex, **body, **bad}
                self.assertEqual(self.live(client, run, "lines", **payload).status_code, 422, bad)
            self.assertEqual(len(self.room(client, run, room_id)["messages"]), 3)

    def test_the_browser_may_send_only_so_much_in_one_call(self):
        with self.client() as client, patch("sabha.room_realtime.MAX_LINES", 3), patch("sabha.room_realtime.MAX_TOOL_CALLS", 2):
            run, room_id, alex, _ = self.started(client)
            for _ in range(3):
                self.say(client, run, alex, "Another thought.")
            blocked = self.live(client, run, "lines", participant_id=alex, event_id=str(uuid4()), text="Too many.", source="chat")
            self.assertEqual(blocked.status_code, 429)
            self.assertEqual([self.tool(client, run, "read_scratchpad").status_code for _ in range(3)], [200, 200, 429])
            self.assertEqual(len(self.room(client, run, room_id)["messages"]), 3)

    # ---- the standup, run by the model's tool calls

    def test_the_model_runs_the_round_and_each_update_is_credited_to_whoever_spoke_last(self):
        with self.client() as client:
            run, room_id, alex, _ = self.started(client)
            self.assertEqual(self.teammate(client, run, room_id, "Maya").status_code, 200)
            room = self.room(client, run, room_id)
            self.assertEqual([(m["speaker"], m["source"]) for m in room["messages"]], [("Maya", "teammate")])   # nobody reacted for the server
            update = self.tool(client, run, "standup_update", update="Finished the login redesign.")
            self.assertEqual(update.json(), {"result": {"current_speaker": "Alex"}})
            said = self.say(client, run, alex, "I am blocked on staging access for checkout.")
            result = self.tool(client, run, "standup_update", update="Working on checkout.",
                               blocker="blocked on staging access")
            self.assertEqual(result.json()["result"]["current_speaker"], "Priya")
            room = self.room(client, run, room_id)
            blockers = [note for note in room["notes"] if note["kind"] == "blocker"]
            self.assertEqual([(note["body"], note["event_id"]) for note in blockers],
                             [("blocked on staging access", said)])                                  # tied to Alex's own words
            self.assertEqual([entry["speaker"] for entry in room["standup"]["updates"]], ["Maya", "Alex"])
        self.assertEqual(self.model.calls, ["Maya"])

    def test_a_blocker_the_speaker_never_said_is_not_saved_and_an_update_out_of_turn_is_refused(self):
        with self.client() as client:
            run, room_id, alex, _ = self.started(client)
            self.say(client, run, alex, "Hello everyone.")
            early = self.tool(client, run, "standup_update", update="Trying to go first.")
            self.assertEqual(early.json(), {"result": {"error": "Waiting for Maya"}})
            self.teammate(client, run, room_id, "Maya")
            made_up = self.tool(client, run, "standup_update", update="Done.", blocker="Legal review of the contract")
            self.assertIn("blocker_ignored", made_up.json()["result"])
            self.assertEqual([n for n in self.room(client, run, room_id)["notes"] if n["kind"] == "blocker"], [])

    def test_saving_a_note_is_credited_to_the_last_speaker_and_holds_their_turn(self):
        with self.client() as client:
            run, room_id, alex, _ = self.started(client)
            self.teammate(client, run, room_id, "Maya")
            self.tool(client, run, "standup_update", update="Done.")
            said = self.say(client, run, alex, "Please note that the release moves to Friday.")
            result = self.tool(client, run, "save_meeting_note", kind="note", body="Release moves to Friday.")
            self.assertEqual(result.json()["result"], {"saved": True, "kind": "note", "body": "Release moves to Friday."})
            room = self.room(client, run, room_id)
            self.assertEqual([(n["kind"], n["event_id"]) for n in room["notes"]], [("note", said)])
            self.assertTrue(room["standup"]["held_for_update"])

    def test_a_person_can_hand_the_floor_to_a_teammate_who_then_speaks_for_themselves(self):
        with self.client() as client:
            run, room_id, alex, _ = self.started(client)
            self.say(client, run, alex, "Priya, how is the release going?")
            self.assertEqual(self.tool(client, run, "give_floor", name="Priya").json(), {"result": {"floor": "Priya"}})
            self.assertEqual(self.room(client, run, room_id)["floor"], {"participant_id": next(
                p["id"] for p in self.room(client, run, room_id)["participants"] if p["name"] == "Priya"), "reason": "asked"})
            self.assertEqual(self.teammate(client, run, room_id, "Priya").status_code, 200)
            self.assertEqual(self.teammate(client, run, room_id, "Lee").status_code, 409)             # Lee was not asked
        self.assertEqual(self.model.calls, ["Priya"])

    def test_a_tool_call_the_room_does_not_have_is_refused_and_a_broken_one_does_not_crash(self):
        with self.client() as client:
            run, room_id, alex, _ = self.started(client)
            self.say(client, run, alex, "Hello.")
            self.assertEqual(self.tool(client, run, "delete_everything").status_code, 404)
            self.assertEqual(client.post(f"/api/demos/{run}/room-live/tools/standup_end", json={"arguments": []}).status_code, 422)
            broken = self.tool(client, run, "save_meeting_note", kind="note")
            self.assertEqual(broken.status_code, 200)
            self.assertIn("error", broken.json()["result"])
            missing = "/api/demos/00000000-0000-4000-8000-000000000000"
            self.assertEqual(client.post(f"{missing}/room-live/tools/standup_end", json={"arguments": {}}).status_code, 404)

    def test_a_ticket_is_created_for_a_person_who_asked_but_never_because_of_a_teammate(self):
        with self.client() as client:
            run, room_id, alex, _ = self.started(client)
            tools = {tool["name"]: tool for tool in self.sessions[0]["session"]["tools"]}
            project = tools["jira_create_issue"]["parameters"]["properties"]["project"]["enum"][0]
            self.say(client, run, alex, "Please create a Jira ticket for the login bug.")
            created = self.tool(client, run, "jira_create_issue", project=project, title="Fix the login bug").json()["result"]
            self.assertTrue(created["created"], created)
            self.assertEqual(self.room(client, run, room_id)["actions"][0]["payload"]["key"], created["key"])
            self.teammate(client, run, room_id, "Maya")
            refused = self.tool(client, run, "jira_create_issue", project=project, title="Fix something else").json()["result"]
            self.assertIn("error", refused)
            self.assertEqual(len(self.room(client, run, room_id)["actions"]), 1)

    # ---- teammates and the quiet room

    def test_a_teammate_line_costs_the_run_a_unit_and_stops_when_the_runs_meeting_time_is_used(self):
        with patch.dict("os.environ", {"SABHA_DEMO_RUN_UNIT_LIMIT": "1"}), self.client() as client:
            run, room_id, alex, _ = self.started(client)
            self.assertEqual(self.teammate(client, run, room_id, "Maya").status_code, 200)
            self.say(client, run, alex, "Priya, what about you?")
            self.tool(client, run, "give_floor", name="Priya")
            over = self.teammate(client, run, room_id, "Priya")
            self.assertEqual(over.status_code, 429)
            self.assertEqual([m["speaker"] for m in self.room(client, run, room_id)["messages"]], ["Maya", "Alex"])

    def test_a_quiet_room_moves_the_round_on_and_tells_the_model_what_happened(self):
        with self.client() as client:
            run, room_id, alex, _ = self.started(client)
            self.teammate(client, run, room_id, "Maya")
            self.tool(client, run, "standup_update", update="Done.")                                  # now it is Alex's turn
            position = self.room(client, run, room_id)["messages"][-1]["position"]
            self.assertEqual(self.live(client, run, "silence", after_position=position - 1).json(), {"event": None})   # stale
            event = self.live(client, run, "silence", after_position=position).json()["event"]
            self.assertIn("quiet_timeout", event)
            self.assertIn("Alex", event)
            self.assertIn("Priya", event)
            self.assertEqual(self.room(client, run, room_id)["standup"]["remaining"][0], "Priya")
        self.assertEqual(self.model.calls, ["Maya"])


if __name__ == "__main__":
    unittest.main()
