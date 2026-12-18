"""Verify the agent accepts a caller-built system prompt and richer turn context."""

import unittest

from sabha.agent import Agent, Context, Tool, schema


class RecordingModel:
    def __init__(self, *replies):
        self.replies = iter(replies)
        self.requests = []

    def reply(self, messages, tools):
        self.requests.append((list(messages), [tool["function"]["name"] for tool in tools]))
        return next(self.replies)


class OneTool:
    def __init__(self, name="a", delegatable=False):
        self.name = name
        self.delegatable = delegatable

    def tools(self):
        return [Tool(self.name, "Does a thing.", schema({}), lambda context: {"ok": True},
                     delegatable=self.delegatable)]


class AgentPromptingTests(unittest.TestCase):
    def test_system_builder_receives_exactly_the_registered_tools(self):
        seen = []

        def build(tools):
            seen.append([tool.name for tool in tools])
            return "CUSTOM SYSTEM"

        model = RecordingModel({"content": "ok"})
        Agent(model, [OneTool("a")]).run(Context("room", "Priya"), "hello", system=build)
        self.assertEqual(seen, [["a"]])
        self.assertEqual(model.requests[0][0][0], {"role": "system", "content": "CUSTOM SYSTEM"})
        self.assertEqual(model.requests[0][1], ["a"])

    def test_delegate_is_listed_only_with_delegatable_tools(self):
        seen = []
        model = RecordingModel({"content": "ok"})
        Agent(model, [OneTool("a", delegatable=True)]).run(
            Context("room", "Priya"), "hello", system=lambda tools: seen.append([tool.name for tool in tools]) or "x")
        self.assertEqual(sorted(seen[0]), ["a", "delegate"])
        self.assertEqual(sorted(model.requests[0][1]), ["a", "delegate"])

    def test_without_a_system_builder_the_default_instructions_are_unchanged(self):
        model = RecordingModel({"content": "ok"})
        Agent(model, [OneTool("a")]).run(Context("room", "Priya"), "hello")
        self.assertIn("You are Sabha AI", model.requests[0][0][0]["content"])

    def test_the_default_instructions_open_with_the_role(self):
        from sabha.agent import ROLE
        model = RecordingModel({"content": "ok"})
        Agent(model, [OneTool("a")]).run(Context("room", "Priya"), "hello")
        self.assertTrue(model.requests[0][0][0]["content"].startswith(ROLE))

    def test_a_tool_that_chokes_on_a_wrong_typed_argument_returns_an_error_result(self):
        calls = [{"id": "1", "type": "function", "function": {"name": "shout", "arguments": '{"text": null}'}}]
        model = RecordingModel({"tool_calls": calls}, {"content": "Sorry, that failed."})

        class Shout:
            def tools(self):
                return [Tool("shout", "Upper-cases text.", schema({"text": {"type": "string"}}), lambda context, text: text.upper())]

        reply = Agent(model, [Shout()]).run(Context("room", "Priya", ("Priya",)), "hi")
        self.assertEqual(reply, "Sorry, that failed.")
        tool_message = model.requests[1][0][-1]
        self.assertEqual(tool_message["role"], "tool")
        self.assertIn("Tool call failed", tool_message["content"])

    def test_context_defaults_keep_existing_callers_working(self):
        context = Context("room", "Priya")
        self.assertEqual((context.participants, context.event_id, context.utterance), ((), None, ""))

    def test_tools_receive_the_event_and_utterance_from_the_context(self):
        captured = []

        class Spy:
            def tools(self):
                return [Tool("spy", "Records its context.", schema({}), lambda context: captured.append(context) or {})]

        model = RecordingModel(
            {"tool_calls": [{"id": "1", "type": "function", "function": {"name": "spy", "arguments": "{}"}}]},
            {"content": "done"},
        )
        context = Context("room", "Priya", ("Priya",), event_id="event-1", utterance="I am blocked")
        Agent(model, [Spy()]).run(context, "I am blocked")
        self.assertEqual((captured[0].event_id, captured[0].utterance), ("event-1", "I am blocked"))


if __name__ == "__main__":
    unittest.main()
