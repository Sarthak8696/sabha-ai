# Sabha AI local operations

## Run the browser room

Install the web dependencies and start the app with Python 3.11+:

```sh
python3 -m pip install -r requirements-web.txt
python3 -m uvicorn sabha.web:app --host 127.0.0.1 --port 8000
```

Open the HTTP address shown by Uvicorn (such as `http://127.0.0.1:8000`), choose a mode, and mark who is present on the participant tiles. **Join with mic** starts the meeting once microphone access is ready. Use **Start in chat** for typed updates. The top toolbar controls your mic and playback. **Leave** stops capture and timers in your tab and keeps the room available for review. The side panel has **Transcript**, **Notes**, and **People** tabs.

- **Facilitator** opens the standup and calls on the first participant by name. Use **Speaking as** to play the demo roles. After five seconds of quiet, it moves to the next pending speaker. Completed updates are saved without being read back. If everyone is quiet, the room stays open for missing updates and stops prompting until someone responds.
- **Transcribe** stays silent while someone else leads. It records completed utterances and saves clear decisions, blockers, and action items as notes.

Spoken turns submit automatically. After a short pause, Smart Turn scores the ending of the utterance on the room server. When it is uncertain, the browser keeps listening and uses five seconds of quiet as a fallback. The model weights download on first use. To warm the local cache before a demo, run `python3 -c 'from sabha.providers.turn import load_smart_turn; load_smart_turn()'`, or point `SABHA_SMART_TURN_MODEL` at an existing Smart Turn v3.2 CPU ONNX file. There is no fixed duration cutoff for browser WAV turns. **Mute mic** stops capture. A refresh in the same tab restores the room and transcript with the microphone off. Use **New room** to start in a different mode. Attendance in the browser demo is selected manually.

You can call the assistant **Sabha** or **Sabha AI**. Say its name and then make a request, or ask it to take a note in one turn. Saved notes and blockers appear beside the transcript, including outside standups.

The browser sends each completed turn to the agent with recent conversation, the meeting facts, and the tools for that room. The model decides whether to reply, use a skill, or stay quiet (it answers `[silent]`). Sabha AI can also read and update an internal scratchpad. Scratchpad entries persist in the room database and are excluded from the transcript and notes panel.

SQLite is the default and needs no database setup. The room stores speaker-attributed transcript entries and standup state in `.sabha/rooms.sqlite3`. Set `SABHA_DATA_DIR` to change the directory. For Postgres, install `psycopg[binary]` and set `SABHA_ROOMS_DSN`. The app creates room tables in the `sabha_rooms` schema on startup. For a clean demo you can pick either database at the start. There is no data transfer between them yet.

Set `SARVAM_API_KEY` in the shell that starts Uvicorn. The room defaults to Sarvam for the agent loop, transcription, and spoken replies. An OpenAI key alone leaves the default voice setup unavailable.

| Stage | Sarvam default | Independent override |
| --- | --- | --- |
| Agent loop | `sarvam-105b-conversations`, configurable with `SARVAM_MODEL` | `SABHA_AGENT_PROVIDER=openai`, `OPENAI_API_KEY`, and optional `OPENAI_MODEL` |
| Transcription | `saaras:v4` with language detection and original-language output. Override with `SARVAM_STT_MODEL` and `SARVAM_STT_LANGUAGE`. | `SABHA_STT_PROVIDER=openai` and `OPENAI_API_KEY` |
| Spoken replies | Bulbul v4 Flash with Zarina's feminine, conversational Indian English voice, `zarina_en_conversation`. Choose the persona, language, pace, and temperature with `SARVAM_SPEAKER`, `SARVAM_LANGUAGE`, `SARVAM_TTS_PACE`, and `SARVAM_TTS_TEMPERATURE`. | `SABHA_TTS_PROVIDER=openai` or `elevenlabs`. ElevenLabs requires `ELEVENLABS_API_KEY`. `ELEVENLABS_VOICE_ID` is optional and defaults to a premade voice, and `ELEVENLABS_MODEL` is optional. |

Click **Spoken replies on** to switch to chat only or **Play last reply** to hear one reply. The room starts playback as MP3 chunks arrive in supported browsers and uses full-clip playback elsewhere. The mic stays active during replies so you can start speaking to cut in. **Stop reply** also stops output. The stage shows any provider or playback errors.

### Run the workspace demo with a full meeting

The demo app (`sabha.demo:app`) adds four simulated teammates, a join form, Jira and GitLab tools, and a guided tour. Put your keys in a `.env` file that Git ignores, then load it into the shell that starts Uvicorn. The app does not read `.env` itself.

```sh
cat > .env <<'ENVFILE'
OPENAI_API_KEY=...
OPENAI_MODEL=gpt-4.1
ELEVENLABS_API_KEY=...
SABHA_AGENT_PROVIDER=openai
SABHA_STT_PROVIDER=openai
SABHA_TTS_PROVIDER=elevenlabs
SABHA_DEMO_VOICE=1
ENVFILE
set -a; source .env; set +a
python3 -m uvicorn sabha.demo:app --host 127.0.0.1 --port 8001
```

Open `http://127.0.0.1:8001`. The first visit starts the tour. Select **Tour** to start it again.

`OPENAI_MODEL` defaults to `gpt-4.1-mini`. In rehearsal that model sometimes wrote a tool name into its spoken line, so the demo example uses `gpt-4.1`.

| Variable | What it does |
| --- | --- |
| `SABHA_DEMO_VOICE=1` | Turns on model-backed chat, the microphone, and speech for the demo room and Ask Sabha AI. Without it the dashboard stays browsable and the room asks you to enable it. |
| `SABHA_DEMO_RUN_UNIT_LIMIT` | Provider units one run may use before the room stops. The default is 80. A message costs 1, a microphone turn 2, a teammate turn 1, starting the meeting 1, and each playback 1. The dashboard stays available. |
| `SABHA_DEMO_TICKET_LIMIT` | Tickets one run may create. The default is 10. |
| `SABHA_DEMO_VOICE_DAILY_LIMIT` | Optional deployment-wide cap on the same units. |
| `OPENAI_API_KEY` with `SABHA_DEMO_REALTIME` unset | Turns on live voice in Ask Sabha AI and in the demo meeting room: a call screen with a mic and hang-up, and the chat as a slide-over transcript. In the room, Sabha AI runs the standup by voice. Set `SABHA_DEMO_REALTIME=0` to turn it off and use the Sarvam microphone instead. |
| `SABHA_REALTIME_MODEL`, `SABHA_REALTIME_VOICE` | The live voice model (default `gpt-realtime-2.1`) and voice (default `marin`). |
| `SABHA_REALTIME_SESSION_SECONDS`, `SABHA_REALTIME_ROOM_SECONDS` | How long one live session may last in Ask Sabha AI (default 120, limit 600) and in the meeting room (default 300, limit 900). |
| `SABHA_REALTIME_SESSIONS_PER_RUN` | Live sessions one run may start, Ask and the room together. The default is 3. A session costs one unit of `SABHA_DEMO_VOICE_DAILY_LIMIT` for every 12 seconds it may last, so 10 for an Ask session and 25 for a room session. The daily limit defaults to 300 for live voice when it is not set. |
| `ELEVENLABS_TEAMMATE_VOICE_IDS` | Optional voices for simulated teammates, such as `maya=VOICE_ID,priya=VOICE_ID`. A teammate without a voice stays text only. The free plan only allows premade voices. |

Only Sabha AI speaks by default. Rotate any key that has appeared in a chat, a log, or a shared screen.

### Audition the room voice

With `SARVAM_API_KEY` set, generate the same handoff, blocker question, and Hinglish line with Zarina, Simran, and Roopa. Add `--include-hinglish` to compare Simran's Hinglish persona. Pick an output directory with no previous audition files.

```sh
python3 -m sabha.voice_audition /tmp/sabha-voice-audition --include-hinglish
```

To try Simran at a slightly slower pace in the real meeting room, restart that server with these settings:

```sh
SARVAM_SPEAKER=simran_en_conversation SARVAM_TTS_PACE=0.95 \
  SABHA_BLOCKER_FOLLOWUP_SECONDS=15 python3 -m uvicorn sabha.web:app --host 127.0.0.1 --port 8000
```

Sarvam's default pace is `1.0` and its default temperature is `0.6`. [Sarvam voice catalog](https://docs.sarvam.ai/api/api-guides-tutorials/text-to-speech/voices) · [Streaming speech settings](https://docs.sarvam.ai/api-reference/text-to-speech/convert-stream)

### Try proactive blocker follow-ups

Start the room with the review interval set. Use the same shell where your configured agent API key is available.

```sh
SABHA_BLOCKER_FOLLOWUP_SECONDS=15 python3 -m uvicorn sabha.web:app --host 127.0.0.1 --port 8000
```

1. Open a fresh demo room and choose **Transcribe**. Join with the mic or start in chat.
2. Say or type “Checkout is on hold until the staging credentials arrive.” You can say it to another participant without naming Sabha AI.
3. Copy the room address and close the tab. Leave Uvicorn running. After the review interval, reopen that same address and look in **Follow-ups**. **View in transcript** highlights the original utterance.

The server saves the in-app message while the tab is closed. It catches up after a restart with the same database and follow-ups enabled. Before the deadline, an explicit update that clears the same blocker or marking it resolved on the workspace dashboard suppresses the follow-up. Unset the interval or set it to `0` to disable the worker.

## Build order

See the [architecture and Mermaid diagrams](architecture.md) for how the current build works, the [design checklist](design-checklist.md) for pending requirements, and the [private beta plan](beta-release.md) for verified workflows and release gates.

1. Prove Teams join, speaker-labeled transcript delivery, and a fixed acknowledgement in meeting chat. Test one audible line independently.
2. Build a browser room with two sample discussion topics and typed input. Prove request, clarification, draft, approval, and wrap-up using a demo issue board.
3. Connect the standup skill to the browser room with explicit start and stop, participant turns, blocker capture, and a wrap-up. Use typed requests to compare model behavior on the same inputs.
4. Verify hands-free browser standups on a real microphone, including a thinking pause and a second update without touching the microphone controls. Connect Teams if the transport test passes and verify spoken invocation there too.
5. Add second-meeting blocker follow-up. Add decision documents and editable diagrams once the core workflows are reliable.

## Project history

This repository starts on November 29, 2026. An earlier personal prototype explored meeting transport and turn-taking. This baseline uses that spike as background and imports none of its code or Git history.

## Run the agent locally

The first implementation is a Python 3.11+ CLI. Set `SARVAM_API_KEY` in your environment, then run successive commands with the same session ID.

```sh
python3 -m sabha --session demo --speaker Priya --participant Priya --participant Lee "Sabha AI, run the standup"
python3 -m sabha --session demo --speaker Priya "I tested the deploy. I'm blocked on staging credentials."
python3 -m sabha --session demo --speaker Lee "I reviewed the migration. No blockers."
python3 -m unittest discover -s tests -v
```

- **Skills.** A Python skill exposes `tools() -> list[Tool]`. Pass the skill to `Agent`, or set `SABHA_SKILLS` to a comma-separated list of trusted `module:factory` entries. A factory takes no arguments and returns a skill instance. The tool handler receives the session context plus its arguments.
- **Delegation.** The parent can call `delegate` with a self-contained task. The child uses the same model, sees explicitly delegatable tools, and returns its answer as a tool result. Both share a call budget. Exhaustion raises an error. A regular turn ends on a model reply with zero tool calls.

### Try voice on macOS

With FFmpeg installed and `SARVAM_API_KEY` set, run:

```sh
python3 -m sabha --session voice-demo --speaker Priya --participant Lee \
  --participant Priya --listen --seconds 8 --speak
```

Press Enter, say “Sabha AI, run the standup,” and wait for the recorded window to finish. Grant your terminal microphone access if macOS prompts you. The CLI uses Sarvam to transcribe the recording, prints what it heard, and plays Sabha AI's reply. The `--speaker` flag supplies the participant label. Use `--mic-device` to select a different input or `--stt openai` with `OPENAI_API_KEY` to change transcription providers.

With `--speak`, replies stream through Sarvam Bulbul v4 Flash using `ffplay`. Use `--tts openai` with `OPENAI_API_KEY` for the OpenAI voice.

Select the agent provider independently with `--agent-provider openai` and set `OPENAI_API_KEY` and `OPENAI_MODEL` for that override. The default `sarvam-105b-conversations` can be changed with `--agent-model` or `SARVAM_MODEL`. The selected provider also handles agent memory summaries.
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

Install the optional MCP SDK with `python3 -m pip install mcp` before enabling an MCP connector. Use administrator-controlled Streamable HTTP endpoints and allowlist the tools Sabha AI can call. The adapter opens a fresh connection for discovery and each invocation. MCP tools are excluded from subagent delegation by default.

Keep the web connector disabled where public search is disallowed. This controls tool availability. The CLI still uses the configured agent model. Connector metadata is represented separately from credentials so a future registry service can store it independently.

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

### Open the local workspace admin

Install the browser and Postgres extras and set `SABHA_CONTROL_DSN` to a development database. Re-run `init` after upgrading an existing control plane.

```sh
python3 -m pip install -e '.[web,postgres]'
python3 -m sabha.control_plane init
WORKSPACE_ID=$(uuidgen)
python3 -m sabha.control_plane create-account "$WORKSPACE_ID" 'Demo workspace'
python3 -m sabha.control_plane grant-access "$WORKSPACE_ID" 'admin@example.test' --role owner
```

Use the user ID printed by the last command with `python3 -m sabha.control_plane issue-admin-session USER_ID`. Keep the printed access code private and use it to sign in. It expires after eight hours and sign-out revokes it.

```sh
SABHA_ADMIN_LOCAL_HTTP=1 python3 -m uvicorn sabha.web:app --host 127.0.0.1 --port 8768
```

Open `http://127.0.0.1:8768/admin`. Review connector drafts before provisioning them through `put-connector`. The admin page can then enable or disable the approved registration for the CLI. The meeting-default and Entra forms save workspace preferences. They take effect in meetings once the tenant runtime and SSO are wired up. Use TLS for non-loopback access and keep the demo room local until the hosted room authorization gates pass.

Under **Meetings**, choose **New browser room** to create a named room whose transcript and notes are saved to that workspace. Use **View record** to read them after leaving. **Calendar** saves Teams meeting links for manual opening. See the [Teams pilot plan](teams-pilot.md) for automatic attendance and on-demand chat requests.
