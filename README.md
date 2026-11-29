# Sabha AI

Sabha is a meeting teammate you can ask to draft a ticket, capture a decision, or run a standup. It replies in chat by default. Spoken replies are optional in either workflow.

## First workflows

1. **Delegate a task.** Say or type “Sabha, create a ticket for that.” Sabha uses the recent discussion, asks which topic you mean if needed, and drafts a ticket with a supporting excerpt. Approve the draft to create an issue. The wrap-up links to it.
2. **Run a standup.** Ask “Sabha, run the standup.” Sabha opens the round, calls on people in turn, collects updates and blockers, and shares a wrap-up. It can do this entirely in chat. Once blocker history is implemented, it can ask about an unresolved blocker from an earlier standup. People can still delegate tasks during the round.

## Build order

1. Prove Teams join, speaker-labeled transcript delivery, and a fixed acknowledgement in meeting chat. Test one audible line independently.
2. Build a browser room with two sample discussion topics and typed input. Prove request, clarification, draft, approval, and wrap-up using a demo issue board.
3. Add the standup skill with explicit start and stop, participant turns, blocker capture, and a wrap-up. Use the same chat and artifact workflow during the standup.
4. Add browser push-to-talk and connect Teams if the transport test passes. Verify the public demo with someone outside the project.
5. Add second-meeting blocker follow-up. Add decision documents and editable diagrams once the core workflows are reliable.

## Submission baseline

This repository starts on November 29, 2026. An earlier personal prototype explored meeting transport and turn-taking. This baseline uses that spike as background and imports none of its code or Git history.

## Run the agent locally

The first implementation is a Python 3.11+ CLI. Set `OPENAI_API_KEY` and `OPENAI_MODEL` in your environment, then run successive commands with the same session ID.

```sh
python3 -m sabha --session demo --speaker Priya --participant Priya --participant Lee "Sabha, run the standup"
python3 -m sabha --session demo --speaker Priya "I tested the deploy. I'm blocked on staging credentials."
python3 -m sabha --session demo --speaker Lee "I reviewed the migration. No blockers."
python3 -m unittest discover -s tests -v
```

- **Skills.** A Python skill exposes `tools() -> list[Tool]`. Pass the skill to `Agent`, or set `SABHA_SKILLS` to a comma-separated list of trusted `module:factory` entries. A factory takes no arguments and returns a skill instance. The tool handler receives the session context plus its arguments.
- **Delegation.** The parent can call `delegate` with a self-contained task. The child uses the same model, sees explicitly delegatable tools, and returns its answer as a tool result. Both share a call budget. Exhaustion raises an error. A regular turn ends on a model reply with zero tool calls.
## Configure connectors

The connector registry starts empty. Enable each connector explicitly in the `SABHA_CONNECTORS` JSON array. Environment variables for credentials only supply secrets to enabled connectors. The connector name prefixes its exposed tools, so multiple Jira sites or MCP servers can coexist.

```json
[
  {
    "name": "web", "kind": "brave", "description": "Public web search",
    "version": "1", "url": "https://api.search.brave.com/res/v1/web/search",
    "enabled": true, "credentials": {"api_key": "BRAVE_SEARCH_API_KEY"}
  },
  {
    "name": "jira", "kind": "jira", "description": "Read-only team issue tracker",
    "version": "1", "url": "https://example.atlassian.net", "enabled": true,
    "credentials": {"email": "JIRA_EMAIL", "api_token": "JIRA_API_TOKEN"}
  },
  {
    "name": "docs", "kind": "mcp", "description": "Internal docs",
    "version": "1", "url": "http://localhost:8000/mcp", "enabled": false,
    "allowed": ["lookup"]
  }
]
```

Install the optional MCP SDK with `python3 -m pip install mcp` before enabling an MCP connector. Use administrator-controlled Streamable HTTP endpoints and allowlist the tools Sabha can call. The adapter opens a fresh connection for discovery and each invocation. MCP tools are excluded from subagent delegation by default.

Keep the web connector disabled where public search is disallowed. This controls tool availability. The CLI still uses the configured OpenAI model. Connector metadata is represented separately from credentials so a future registry service can store it independently.

For a new native adapter, set `SABHA_CONNECTOR_FACTORIES` to a comma-separated list of trusted `kind=module:factory` entries. The factory takes the connector registration, its configuration row, and the environment mapping, then returns an adapter exposing `tools()`. A new MCP server uses the existing `mcp` kind and needs only a registration row. An enabled registration needs a matching factory at runtime.

## Storage and compaction

Local runs use two SQLite files in `.sabha/` (override with `SABHA_DATA_DIR`). Product state such as the standup roster, updates, and blockers lives in `product.sqlite3`. Agent context lives in `agent.sqlite3` and has five layers:

1. **Raw archive.** Completed input and reply turns stay available for inspection.
2. **Recent turns.** Recent conversation stays verbatim in model context.
3. **Batch summaries.** Older turns are compacted in batches.
4. **Rolling summary.** Older batch summaries merge into a running digest.
5. **Pinned facts.** Explicitly pinned facts remain verbatim and are scoped to the session.

The thresholds use turn counts. Model summaries are lossy. Product state is the source of truth for standup data. For a hosted pilot, start with Postgres and separate product and agent schemas so their retention and permissions can evolve independently. Add a separate database or search index once isolation, workload, or retrieval needs justify it.

## Postgres connector registry and accounts

The `sabha_control` schema stores accounts (workspaces), users, account memberships, external identity mappings, and account-scoped connector registrations. Connector rows store environment-variable references for secrets. Local product state and agent memory still use SQLite.

To use Postgres, install `psycopg[binary]`, set `SABHA_CONTROL_DSN`, and run:

```sh
python3 -m sabha.control_plane init
export SABHA_ACCOUNT_ID="$(python3 -c 'from uuid import uuid4; print(uuid4())')"
python3 -m sabha.control_plane create-account "$SABHA_ACCOUNT_ID" "Demo workspace"
python3 -m sabha.control_plane put-connector "$SABHA_ACCOUNT_ID" connector.json
```

Use one connector object from the JSON example above as `connector.json`. Running `put-connector` again updates it by name in that account. With a DSN configured, the CLI reads connectors only from the selected Postgres account. Keep this CLI server-side for pilots. The account ID selects a workspace for a trusted operator. Email verification, sign-in, membership authorization, and Entra token validation still need an application layer.

For a hosted pilot, provision private RDS Postgres and connect from the app with TLS certificate verification. Use separate roles for schema administration and app access. A controlled Teams meeting demo can start with a meeting link and provider bot. A native Teams tab with seamless sign-in is a separate integration that uses Microsoft Entra app registration and token validation.
