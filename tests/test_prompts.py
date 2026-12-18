"""Verify the room and teammate prompts are generated from real state and tools."""

import unittest

from sabha.agent import ROLE, Tool, schema
from sabha.prompts import SILENT, is_silent, room_prompt, spoken, teammate_prompt


def tool(name, description=None):
    return Tool(name, description or f"Does {name}.", schema({}), lambda context: {})


def tool_section(prompt):
    body = prompt.split("Tools available right now\n", 1)[1].split("\n\nThe meeting\n", 1)[0]
    return [line for line in body.splitlines() if line.startswith("- ")]


FACTS = {
    "mode": "facilitator",
    "present": ["Maya (Head of Engineering)", "Priya (Release Engineering Lead)"],
    "standup": {"active": True, "remaining": ["Maya", "Priya"], "updates": []},
}


class RoomPromptTests(unittest.TestCase):
    def test_tool_section_lists_each_registered_tool_once(self):
        prompt = room_prompt("facilitator", [tool("standup_update"), tool("jira_create_issue", "Create a Jira issue.")], FACTS)
        self.assertEqual(tool_section(prompt), ["- standup_update: Does standup_update.",
                                                "- jira_create_issue: Create a Jira issue."])
        self.assertNotIn("gitlab_create_issue", prompt)

    def test_prompt_changes_when_a_tool_is_removed(self):
        self.assertIn("jira_create_issue", room_prompt("facilitator", [tool("jira_create_issue")], FACTS))
        self.assertNotIn("jira_create_issue", room_prompt("facilitator", [], FACTS))

    def test_facts_are_rendered(self):
        prompt = room_prompt("facilitator", [], FACTS)
        for expected in ("Mode: facilitator", "Maya (Head of Engineering)", "Priya (Release Engineering Lead)",
                         "Up next: Maya", "Still to speak: Maya, Priya"):
            self.assertIn(expected, prompt)

    def test_standup_facts_cover_waiting_finished_and_absent_states(self):
        waiting = dict(FACTS, standup={"active": True, "waiting": True, "remaining": ["Lee"],
                                       "updates": [{"speaker": "Maya"}]})
        self.assertIn("paused", room_prompt("facilitator", [], waiting))
        self.assertIn("Already spoke: Maya", room_prompt("facilitator", [], waiting))
        self.assertIn("not running", room_prompt("facilitator", [], dict(FACTS, standup=None)))

    def test_facilitator_prompt_explains_how_to_open_the_meeting(self):
        prompt = room_prompt("facilitator", [tool("standup_update")], FACTS)
        self.assertIn("meeting started", prompt)
        self.assertIn("Welcome the group", prompt)
        self.assertIn("Do not call standup_start", prompt)

    def test_prompt_defines_the_silence_sentinel(self):
        self.assertIn(SILENT, room_prompt("facilitator", [], FACTS))

    def test_a_question_for_a_teammate_is_handed_over_not_relayed(self):
        prompt = room_prompt("facilitator", [tool("give_floor")], FACTS)
        self.assertIn("is for the teammate, not for you", prompt)
        self.assertIn("do not repeat or relay the question", prompt)

    def test_give_floor_instruction_appears_only_with_the_tool(self):
        self.assertNotIn("give_floor", room_prompt("facilitator", [tool("standup_update")], FACTS))
        with_tool = room_prompt("facilitator", [tool("give_floor")], FACTS)
        self.assertGreater(with_tool.count("give_floor"), 1)

    def test_transcribe_prompt_stays_silent_and_keeps_the_note_rules(self):
        prompt = room_prompt("transcribe", [tool("save_meeting_note")], dict(FACTS, mode="transcribe"))
        self.assertIn("Finish with no public reply.", prompt)
        self.assertIn("- save_meeting_note:", prompt)
        self.assertNotIn("Running a standup", prompt)


class SilenceTests(unittest.TestCase):
    def test_is_silent_variants(self):
        for reply in ("", "   ", "[silent]", "  [SILENT] ", None):
            self.assertTrue(is_silent(reply), repr(reply))
        for reply in ("Okay.", "I am silent", "[silent] but also hello"):
            self.assertFalse(is_silent(reply), repr(reply))


class SpokenTests(unittest.TestCase):
    def test_the_silence_marker_never_reaches_a_posted_line(self):
        self.assertEqual(spoken("Welcome everyone. Maya, go ahead.\n[silent]"), "Welcome everyone. Maya, go ahead.")
        self.assertEqual(spoken("[SILENT] but also hello"), "but also hello")
        self.assertEqual(spoken("  Okay.  "), "Okay.")

    def test_a_reply_that_is_only_the_marker_or_empty_posts_nothing(self):
        for reply in ("[silent]", " [Silent]\n", "", "   ", None):
            self.assertEqual(spoken(reply), "", repr(reply))


class TeammatePromptTests(unittest.TestCase):
    PERSON = {"name": "Aarav", "role": "Release Engineer", "manager": "Priya"}
    RECORDS = {
        "tickets": [{"key": "REL-219", "title": "Checkout runbook update", "status": "In progress",
                     "description": "Aarav is updating the Checkout rollback steps."}],
        "blockers": [],
        "roster": [{"name": "Priya", "role": "Release Engineering Lead"}, {"name": "Lee", "role": "Platform Engineer"}],
    }

    def test_teammate_prompt_uses_only_the_given_records(self):
        prompt = teammate_prompt(self.PERSON, self.RECORDS, "Sabha asked for your standup update")
        for expected in ("Aarav", "Release Engineer", "Priya", "REL-219 · Checkout runbook update · In progress",
                         "Sabha asked for your standup update"):
            self.assertIn(expected, prompt)
        self.assertNotIn("PAY-104", prompt)

    def test_teammate_without_a_manager_or_records_still_renders(self):
        prompt = teammate_prompt({"name": "Maya", "role": "Head of Engineering", "manager": None},
                                 {"tickets": [], "blockers": [], "roster": []}, "Someone asked you a question")
        self.assertIn("Maya", prompt)
        self.assertIn("no tickets", prompt.lower())


if __name__ == "__main__":
    unittest.main()


class RoleTests(unittest.TestCase):
    """Every prompt Sabha runs on opens by saying who she is, what she was made for and what she helps with."""

    def test_the_role_names_the_jobs_she_was_made_for(self):
        text = ROLE.casefold()
        for needed in ("sabha ai", "she/her", "facilitat", "standup", "blocker", "decision", "ticket", "meeting history"):
            self.assertIn(needed, text)

    def test_the_role_says_where_her_help_stops(self):
        self.assertIn("only", ROLE.casefold())

    def test_the_room_prompts_open_with_the_role(self):
        for mode in ("facilitator", "transcribe"):
            self.assertTrue(room_prompt(mode, [], dict(FACTS, mode=mode)).startswith(ROLE), mode)

    def test_the_live_room_prompt_opens_with_the_role(self):
        from sabha.room_realtime import live_instructions
        prompt = live_instructions([], FACTS, {"name": "Alex"})
        self.assertTrue(prompt.startswith(ROLE))

    def test_the_ask_prompts_include_the_role(self):
        from sabha.demo_answers import COMPOSE
        from sabha.realtime_voice import RealtimeSettings, realtime_session
        self.assertIn(ROLE, COMPOSE)
        settings = RealtimeSettings(model="m", voice="v", seconds=120, room_seconds=300, sessions_per_run=3)
        self.assertTrue(realtime_session(settings)["instructions"].startswith(ROLE))
