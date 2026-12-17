"""Verify every meeting line comes from one model-driven agent loop per room event."""

import json
import tempfile
import unittest
from pathlib import Path
from urllib.error import URLError
from uuid import uuid4

from sabha.connectors.demo_trackers import build_demo_registry
from sabha.meeting import (InvalidTurn, TurnProcessingError, handle_silence, record_turn,
                           start_meeting)
from sabha.storage.demo_records import DemoRecords
from sabha.storage.rooms import RoomStore


def tool_call(name, **arguments):
    return {"tool_calls": [{"id": name, "type": "function", "function": {
        "name": name, "arguments": json.dumps(arguments)}}]}


class Model:
    """Replays scripted replies and remembers every request it was sent."""

    def __init__(self, *replies):
        self.replies = iter(replies)
        self.requests = []

    def reply(self, messages, tools):
        self.requests.append({"messages": list(messages), "tools": [tool["function"]["name"] for tool in tools]})
        reply = next(self.replies)
        if isinstance(reply, Exception):
            raise reply
        if callable(reply):
            reply = reply(messages, tools)
        return {"content": reply} if isinstance(reply, str) else reply


class MeetingLoopTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = RoomStore(Path(self.temp.name) / "rooms.sqlite3")
        self.store.initialize()
        DemoRecords.initialize(self.store)

    def room(self, workspace=None, title=None):
        room_id = self.store.create(workspace_id=workspace, title=title)
        with self.store.connect() as db:
            participants, _ = self.store.room(db, room_id).details()
        return room_id, participants

    def start(self, model, room_id, participants, mode="facilitator", present=None, **options):
        ids = [person["id"] for person in participants] if present is None else present
        return start_meeting(self.store, lambda: model, room_id, mode, ids, **options)

    def say(self, model, room_id, person, text, event_id=None, **options):
        return record_turn(self.store, lambda: model, room_id, person["id"], event_id or str(uuid4()), text,
                           "chat", **options)

    def snapshot(self, room_id):
        with self.store.connect() as db:
            return self.store.room(db, room_id).snapshot()

    def agent_lines(self, snapshot):
        return [message["body"] for message in snapshot["messages"] if message["source"] == "agent"]

    def test_every_agent_line_is_the_models_text(self):
        room_id, people = self.room()
        model = Model("Morning, Priya. Whenever you are ready.",
                      tool_call("standup_update", update="Finished the deploy checks"),
                      "Nice. Lee, the floor is yours.")
        state = self.start(model, room_id, people)
        self.assertEqual(self.agent_lines(state), ["Morning, Priya. Whenever you are ready."])
        state = self.say(model, room_id, people[0], "I finished the deploy checks.")
        self.assertEqual(self.agent_lines(state), ["Morning, Priya. Whenever you are ready.",
                                                   "Nice. Lee, the floor is yours."])
        self.assertEqual(state["standup"]["remaining"], ["Lee"])

    def test_no_canned_facilitator_lines_remain_in_source(self):
        source = (Path(__file__).parents[1] / "sabha" / "meeting.py").read_text().casefold()
        for phrase in ("you’re up", "you're up", "that’s everyone", "that's everyone", "still waiting on",
                       "let’s start", "let's start"):
            self.assertNotIn(phrase, source)

    def test_silent_reply_posts_nothing(self):
        room_id, people = self.room()
        model = Model("[silent]", "[SILENT]", "   ", "")
        self.start(model, room_id, people)
        for text in ("Lee, did you see the build?", "Yes, it was green.", "Okay."):
            state = self.say(model, room_id, people[0], text)
        self.assertEqual(self.agent_lines(state), [])
        self.assertEqual(len(state["messages"]), 3)

    def test_standup_update_accepts_a_null_blocker_from_the_model(self):
        room_id, people = self.room()
        model = Model("Priya, go ahead.", tool_call("standup_update", update="Finished the deploy checks", blocker=None),
                      "Thanks. Lee, you next.")
        self.start(model, room_id, people)
        state = self.say(model, room_id, people[0], "I finished the deploy checks.")
        self.assertEqual(state["standup"]["remaining"], ["Lee"])
        self.assertEqual(state["standup"]["updates"][0]["blocker"], "")
        self.assertEqual(self.agent_lines(state)[-1], "Thanks. Lee, you next.")

    def test_a_stray_silence_marker_is_stripped_from_the_posted_line(self):
        room_id, people = self.room()
        model = Model("Welcome all. Priya, go ahead.\n[silent]", "Thanks, Priya.\n[silent]", "[silent]")
        state = self.start(model, room_id, people)
        self.assertEqual(self.agent_lines(state), ["Welcome all. Priya, go ahead."])
        state = self.say(model, room_id, people[0], "Sabha, thanks for that.")
        self.assertEqual(self.agent_lines(state), ["Welcome all. Priya, go ahead.", "Thanks, Priya."])

    def test_non_update_from_the_current_speaker_does_not_advance_the_round(self):
        room_id, people = self.room()
        model = Model("Priya, go ahead.", "Yes, it is your turn, Priya.")
        self.start(model, room_id, people)
        state = self.say(model, room_id, people[0], "No, it is my turn, right?")
        self.assertEqual(state["standup"]["remaining"], ["Priya", "Lee"])
        self.assertEqual(state["standup"]["updates"], [])
        self.assertEqual(self.agent_lines(state)[-1], "Yes, it is your turn, Priya.")

    def test_update_tool_advances_and_requires_a_verbatim_blocker_excerpt(self):
        room_id, people = self.room()
        model = Model("Priya first.",
                      tool_call("standup_update", update="Rollout prep", blocker="waiting on staging credentials"),
                      "Thanks.",
                      tool_call("standup_update", update="Migration review", blocker="blocked by something unsaid"),
                      "Thanks Lee.")
        self.start(model, room_id, people)
        event_id = str(uuid4())
        state = self.say(model, room_id, people[0], "I am waiting on staging credentials.", event_id)
        self.assertEqual(state["standup"]["updates"][0]["blocker_event_id"], event_id)
        self.assertEqual(state["notes"], [{"event_id": event_id, "kind": "blocker",
                                            "body": "waiting on staging credentials"}])
        state = self.say(model, room_id, people[1], "I reviewed the migration.")
        self.assertEqual(state["standup"]["updates"][1]["blocker"], "")
        self.assertEqual(len(state["notes"]), 1)
        self.assertFalse(state["standup"]["active"])
        tool_result = json.loads(model.requests[-1]["messages"][-1]["content"])
        self.assertIn("blocker_ignored", tool_result)

    def test_blocker_already_open_in_the_workspace_is_not_added_again(self):
        workspace = str(uuid4())
        earlier, earlier_people = self.room(workspace, "Earlier standup")
        quiet = Model("Go ahead.", tool_call("standup_update", update="Access request",
                                             blocker="Waiting on staging access"), "Noted.")
        self.start(quiet, earlier, earlier_people, present=[earlier_people[0]["id"]])
        self.say(quiet, earlier, earlier_people[0], "Waiting on staging access.")
        today, people = self.room(workspace, "Today's standup")
        model = Model("Go ahead.", tool_call("standup_update", update="Still on access",
                                             blocker="waiting on STAGING access"), "Noted.")
        self.start(model, today, people, present=[people[0]["id"]])
        state = self.say(model, today, people[0], "I am still waiting on staging access.")
        self.assertEqual(state["notes"], [])
        self.assertEqual(state["standup"]["updates"][0]["blocker"], "")
        self.assertIn("already open", json.loads(model.requests[-1]["messages"][-1]["content"])["blocker_ignored"])

    def test_quiet_timeout_moves_the_round_and_the_model_writes_the_line(self):
        room_id, people = self.room()
        model = Model("Priya, you first.", "Lee, would you like to go while Priya thinks?")
        self.start(model, room_id, people)
        state = handle_silence(self.store, lambda: model, room_id, 1)
        self.assertEqual(state["standup"]["remaining"], ["Lee", "Priya"])
        self.assertEqual(self.agent_lines(state)[-1], "Lee, would you like to go while Priya thinks?")
        event = model.requests[-1]["messages"][-1]["content"]
        self.assertIn("quiet_timeout", event)
        self.assertIn("Priya", event)
        self.assertIn("Lee", event)
        before = len(model.requests)
        handle_silence(self.store, lambda: model, room_id, 1)
        self.assertEqual(len(model.requests), before)

    def test_everyone_quiet_pauses_the_round_and_the_model_says_so(self):
        room_id, people = self.room()
        model = Model("Priya, go ahead.", "Lee next.", "I will wait here for both of you.")
        self.start(model, room_id, people)
        handle_silence(self.store, lambda: model, room_id, 1)
        state = handle_silence(self.store, lambda: model, room_id, 2)
        self.assertTrue(state["standup"]["waiting"])
        self.assertEqual(self.agent_lines(state)[-1], "I will wait here for both of you.")
        self.assertIn("paused", model.requests[-1]["messages"][-1]["content"])

    def test_model_failure_rolls_back_start_and_posts_no_agent_line(self):
        room_id, people = self.room()
        failing = Model(URLError("provider down"))
        with self.assertRaises(TurnProcessingError):
            self.start(failing, room_id, people)
        state = self.snapshot(room_id)
        self.assertEqual((state["meeting"], state["standup"], state["messages"]), (None, None, []))
        retry = Model("Welcome, everyone. Priya, you start.")
        state = self.start(retry, room_id, people)
        self.assertEqual(self.agent_lines(state), ["Welcome, everyone. Priya, you start."])

    def test_model_failure_on_a_quiet_timeout_leaves_the_round_untouched(self):
        room_id, people = self.room()
        model = Model("Priya, go ahead.", URLError("provider down"))
        self.start(model, room_id, people)
        with self.assertRaises(TurnProcessingError):
            handle_silence(self.store, lambda: model, room_id, 1)
        self.assertEqual(self.snapshot(room_id)["standup"]["remaining"], ["Priya", "Lee"])

    def test_participant_message_survives_a_failed_reply_and_is_not_duplicated_on_retry(self):
        room_id, people = self.room()
        event_id = str(uuid4())
        with self.assertRaises(TurnProcessingError):
            self.say(Model(URLError("provider down")), room_id, people[0], "Sabha, are you there?", event_id)
        state = self.say(Model("I am here."), room_id, people[0], "Sabha, are you there?", event_id)
        self.assertEqual([m["source"] for m in state["messages"]], ["chat", "agent"])

    def test_blank_message_is_rejected_before_any_model_call(self):
        room_id, people = self.room()
        model = Model()
        with self.assertRaises(InvalidTurn):
            self.say(model, room_id, people[0], "   ")
        self.assertEqual(model.requests, [])

    def test_opening_event_asks_for_a_welcome_and_names_the_first_speaker(self):
        room_id, people = self.room()
        model = Model("Morning all. Priya, what are you working on?")
        self.start(model, room_id, people)
        event = model.requests[0]["messages"][-1]["content"]
        self.assertIn("meeting_started", event)
        self.assertIn("Priya", event)
        self.assertIn("Welcome the group", event)

    def test_the_model_sees_state_transcript_and_open_blockers(self):
        room_id, people = self.room()
        model = Model("Priya, go ahead.", "[silent]")
        self.start(model, room_id, people)
        self.say(model, room_id, people[0], "Sabha, quick check.")
        request = model.requests[-1]["messages"]
        self.assertIn("Up next: Priya", request[0]["content"])
        memory = json.loads(request[1]["content"].split("\n", 1)[1])
        self.assertEqual(memory["participants"], ["Priya", "Lee"])
        self.assertEqual(memory["open_blockers"], [])
        self.assertEqual(memory["recent_transcript"][-1]["body"], "Priya, go ahead.")
        self.assertEqual(request[-1], {"role": "user", "content": "Priya: Sabha, quick check."})

    def test_transcribe_mode_takes_notes_and_never_replies(self):
        room_id, people = self.room()
        model = Model(tool_call("save_meeting_note", kind="note", body="Ship Friday"), "I will chime in anyway.")
        self.start(model, room_id, people, mode="transcribe")
        state = self.say(model, room_id, people[0], "We decided to ship Friday.")
        self.assertEqual(self.agent_lines(state), [])
        self.assertEqual([note["body"] for note in state["notes"]], ["Ship Friday"])
        self.assertEqual(model.requests[0]["tools"], ["save_meeting_note"])
        self.assertIn("silent note-taking", model.requests[0]["messages"][0]["content"])

    def test_prompt_matches_the_turns_tools(self):
        workspace = str(uuid4())
        records = DemoRecords(self.store, workspace)
        room_id, people = self.room(workspace, "Standup")
        records.bootstrap("2026-01-01T00:00:00+00:00")
        build = lambda room, workspace_id: build_demo_registry(room, workspace_id) if workspace_id else None
        model = Model("Priya, go ahead.", "[silent]", "[silent]")
        self.start(model, room_id, people)
        self.say(model, room_id, people[0], "Sabha, can you see Jira?", connectors=build)

        def listed(request):
            prompt = request["messages"][0]["content"]
            section = prompt.split("Tools available right now\n", 1)[1].split("\n\nThe meeting\n", 1)[0]
            return [line[2:].split(":", 1)[0] for line in section.splitlines() if line.startswith("- ")]

        request = model.requests[-1]
        self.assertEqual(listed(request), request["tools"])
        self.assertIn("jira_create_issue", request["tools"])
        records.set_connector_enabled("jira", False)
        self.say(model, room_id, people[0], "Sabha, and now?", connectors=build)
        request = model.requests[-1]
        self.assertEqual(listed(request), request["tools"])
        self.assertNotIn("jira_create_issue", request["tools"])
        self.assertIn("gitlab_create_issue", request["tools"])

    def test_a_ticket_request_creates_the_ticket_through_the_tool_and_the_reply_reports_it(self):
        workspace = str(uuid4())
        room_id, people = self.room(workspace, "Standup")
        DemoRecords(self.store, workspace).bootstrap("2026-01-01T00:00:00+00:00")
        build = lambda room, workspace_id: build_demo_registry(room, workspace_id)

        def report(messages, tools):
            result = json.loads(messages[-1]["content"])
            return {"content": f"Created {result['key']}: {result['title']}."}

        model = Model(tool_call("jira_create_issue", project="REL", title="Add retry to the webhook",
                                assignee="Lee"), report)
        event_id = str(uuid4())
        state = self.say(model, room_id, people[0], "Sabha, create a Jira ticket to add retry to the webhook.",
                         event_id, connectors=build)
        self.assertEqual(self.agent_lines(state), ["Created REL-221: Add retry to the webhook."])
        [action] = state["actions"]
        self.assertEqual((action["event_id"], action["payload"]["key"], action["payload"]["owner"]),
                         (event_id, "REL-221", "Lee"))


if __name__ == "__main__":
    unittest.main()
