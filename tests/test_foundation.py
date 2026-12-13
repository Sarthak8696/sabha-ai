import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from sabha.agent import Agent, Context, ToolBudgetExceeded
from sabha.connectors.mcp import McpConnector
from sabha.connectors.native import Jira, WebSearch
from sabha.connectors.registry import ConnectorRegistration, ConnectorRegistry, load_connectors
from sabha.skills.standup import Standup
from sabha.storage.local import AgentMemory, ProductStore


def call(name, **arguments):
    return {"tool_calls": [{"id": name, "type": "function", "function": {
        "name": name, "arguments": json.dumps(arguments),
    }}]}


class ScriptedModel:
    def __init__(self, *replies):
        self.replies = iter(replies)
        self.requests = []

    def reply(self, messages, tools):
        self.requests.append((list(messages), [tool["function"]["name"] for tool in tools]))
        return next(self.replies)


class FoundationTests(unittest.TestCase):
    def test_loop_delegates_then_resumes_with_tool_results(self):
        model = ScriptedModel(call("delegate", task="Research"), call("web_search", query="Topic"),
                              {"content": "Research complete"}, call("missing"),
                              {"content": "Parent complete"})
        with patch("sabha.connectors.native.request_json", return_value={"web": {"results": []}}):
            registry = ConnectorRegistry()
            registry.register(ConnectorRegistration("web", "Public search", "1", "https://search.example", "brave", True),
                              WebSearch("test"))
            result = Agent(model, [], connectors=registry).run(Context("meeting", "Priya"), "Find sources")
        self.assertEqual(result, "Parent complete")
        self.assertEqual(model.requests[1][1], ["web_search"])
        self.assertEqual(model.requests[2][0][-1]["content"], "[]")
        self.assertIn("Research complete", model.requests[3][0][-1]["content"])
        self.assertIn("error", model.requests[4][0][-1]["content"])

    def test_tool_limit_raises_instead_of_returning_a_final_answer(self):
        model = ScriptedModel(call("missing"), call("missing"))
        with self.assertRaises(ToolBudgetExceeded):
            Agent(model, [], max_tool_calls=1).run(Context("meeting", "Priya"), "Request")

    def test_standup_skill_persists_and_checks_speaker_order(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "product.sqlite3"
            skill = Standup(ProductStore(path))
            priya = Context("meeting", "Priya", ("Priya", "Lee"))
            lee = Context("meeting", "Lee")
            self.assertEqual(skill.start(priya)["current_speaker"], "Priya")
            self.assertIn("error", skill.update(lee, "Worked on fixes"))
            self.assertEqual(skill.update(priya, "Tested deploy", "Waiting for access")["current_speaker"], "Lee")
            model = ScriptedModel(call("standup_update", update="Worked on fixes"), {"content": "Done"})
            self.assertEqual(Agent(model, [Standup(ProductStore(path))]).run(lee, "Worked on fixes"), "Done")
            stored = json.loads(model.requests[-1][0][-1]["content"])
            self.assertTrue(stored["complete"])
            self.assertEqual(stored["updates"][0]["blocker"], "Waiting for access")

    def test_memory_rolls_up_old_batches_without_leaking_other_sessions(self):
        with tempfile.TemporaryDirectory() as directory:
            memory = AgentMemory(Path(directory) / "agent.sqlite3", lambda entries: "Summary: " + " ".join(entries),
                                 recent=1, batch=2, max_batches=1)
            for index in range(7):
                memory.record("meeting", "Priya", f"update {index}", "OK")
            memory.record("other", "Lee", "private", "OK")
            memory.pin("meeting", "issue", "DEMO-42")
            context = memory.context("meeting")
            self.assertIn("Summary: Summary:", context)
            self.assertIn("update 6", context)
            self.assertIn("Pinned issue: DEMO-42", context)
            self.assertNotIn("private", context)
            self.assertEqual(memory.context("meeting"), context)

    def test_jira_uses_read_only_endpoints(self):
        jira = Jira("https://example.atlassian.net", "test@example.com", "token")
        with patch("sabha.connectors.native.request_json", return_value={}) as request:
            jira.issue(None, "DEMO-42")
            self.assertIn("/rest/api/3/issue/DEMO-42?", request.call_args.args[0])
            jira.search(None, "project = DEMO", "cursor")
            self.assertIn("/rest/api/3/search/jql?", request.call_args.args[0])
            self.assertIn("nextPageToken=cursor", request.call_args.args[0])
            self.assertEqual(len(request.call_args.args), 2)

    def test_mcp_tools_are_allowlisted_and_results_return_to_model(self):
        mcp = McpConnector("http://localhost:8000/mcp", ["lookup"])
        registry = ConnectorRegistry()
        registry.register(ConnectorRegistration("docs", "Docs", "1", mcp.url, "mcp", True), mcp)
        definitions = [SimpleNamespace(name=name, description=name, inputSchema={"type": "object"})
                       for name in ("lookup", "delete")]
        model = ScriptedModel(call("docs_lookup", query="how to deploy"), {"content": "Found it"})
        with patch.object(mcp, "_request", side_effect=[definitions, {"content": "runbook"}]) as request:
            result = Agent(model, [], connectors=registry).run(Context("meeting", "Priya"), "Find the runbook")
        self.assertEqual(result, "Found it")
        self.assertEqual(model.requests[0][1], ["docs_lookup", "delegate"])
        self.assertIn("runbook", model.requests[1][0][-1]["content"])
        request.assert_awaited_with("lookup", {"query": "how to deploy"})


    def test_disabled_connectors_do_not_read_credentials_or_discover_tools(self):
        registry = load_connectors([
            {"name": "web", "description": "Public search", "version": "1",
             "url": "https://api.search.brave.com/res/v1/web/search", "kind": "brave",
             "credentials": {"api_key": "UNSET"}},
            {"name": "docs", "description": "Docs", "version": "1",
             "url": "https://example.com/mcp", "kind": "mcp"},
        ], {})
        model = ScriptedModel({"content": "Done"})
        Agent(model, [], connectors=registry).run(Context("meeting", "Priya"), "Search the web")
        self.assertEqual(model.requests[0][1], ["delegate"])
        self.assertEqual([entry.name for entry in registry.registrations()], ["web", "docs"])

    def test_multiple_jira_connectors_have_separate_tool_names(self):
        entries = [
            {"name": name, "description": "Issue tracker", "version": "1", "kind": "jira",
             "url": f"https://{name}.atlassian.net", "enabled": True,
             "credentials": {"email": "EMAIL", "api_token": token}}
            for name, token in (("engineering", "ENG_TOKEN"), ("support", "SUPPORT_TOKEN"))
        ]
        registry = load_connectors(entries, {"EMAIL": "user@example.com", "ENG_TOKEN": "one",
                                             "SUPPORT_TOKEN": "two"})
        self.assertEqual([tool.name for tool in registry.tools()],
                         ["engineering_issue", "engineering_search", "support_issue", "support_search"])

    def test_custom_connector_factory_is_loaded_from_runtime_configuration(self):
        entry = {"name": "status", "description": "Service status", "version": "1",
                 "url": "https://example.com", "kind": "status_api", "enabled": True}
        with patch("sabha.connectors.registry.importlib.import_module") as import_module:
            factory = import_module.return_value.build
            factory.return_value = WebSearch("test")
            registry = load_connectors([entry], {"SABHA_CONNECTOR_FACTORIES": "status_api=example:build"})
        self.assertEqual([tool.name for tool in registry.tools()], ["status_search"])
        self.assertEqual(factory.call_args.args[0].kind, "status_api")

    def test_unknown_kind_can_be_stored_disabled_but_requires_factory_to_enable(self):
        entry = {"name": "status", "description": "Service status", "version": "1",
                 "url": "https://example.com", "kind": "status_api"}
        registry = load_connectors([entry], {})
        self.assertEqual(registry.tools(), [])
        with self.assertRaisesRegex(ValueError, "No adapter factory.*status_api"):
            load_connectors([dict(entry, enabled=True)], {})
