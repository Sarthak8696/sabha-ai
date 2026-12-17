# Sabha AI

**A meeting teammate that runs the room, remembers what happened, and answers what’s changed.**

A *sabha* (सभा) is an assembly, a gathering where people come together to talk and decide what to do. I chose the name because the value of a meeting is in the understanding people build together. That understanding should still be available after everyone leaves.

At work, I’ve seen facilitators asked to lead meetings without the context to move a discussion forward. Someone still has to take notes, check tickets, chase updates, and tell stakeholders what changed. Sabha AI brings that work into one place. It can facilitate a standup, capture decisions and blockers, and answer questions using the workspace’s tickets and meeting history.

## Try Sabha AI

Start at the **workspace dashboard**. Each run opens a fictional launch workspace with tickets, meeting transcripts, decisions, and linked blockers.

**Live demo:** [sabha-ai-production.up.railway.app](https://sabha-ai-production.up.railway.app). Each visit opens its own fictional workspace, and no sign-in is needed. Allow microphone access for spoken questions.

To run it yourself:

```sh
python3 -m pip install -r requirements-web.txt
SABHA_DEMO_VOICE=1 python3 -m uvicorn sabha.demo:app --host 127.0.0.1 --port 8001
```

Open [the local dashboard](http://127.0.0.1:8001). The first visit starts a guided tour that highlights what to click next. Select **Tour** to start it again. Set the provider keys in the server environment to enable the meeting and spoken or typed questions (see [the demo settings](docs/local-operations.md#run-the-workspace-demo-with-a-full-meeting)). The dashboard and fictional records are browsable without a key.

To use OpenAI instead of Sarvam, set `OPENAI_API_KEY`, `SABHA_AGENT_PROVIDER=openai`, `SABHA_STT_PROVIDER=openai`, and `SABHA_TTS_PROVIDER=openai` before starting Uvicorn. [Provider options](docs/local-operations.md)

1. **Integrations** lists the simulated Jira and GitLab connectors available in the demo. They save records to the fictional workspace. Switch one off and Sabha AI loses that tool in the meeting.
2. **Ask Sabha AI** opens a separate question view with text and microphone input. Ask “What’s the status of the Checkout rollout?” and follow its sources to the ticket or meeting excerpt.
3. **Open demo room**, join with a name, and start a Facilitator standup with four simulated teammates. Sabha AI opens it in her own words and asks each person for an update.
4. Ask her to “create a ticket for the flaky checkout test and assign it to Lee”. She picks Jira or GitLab and calls its tool, and the ticket appears as a card in the chat and on the **Tickets** board.
5. Back on the dashboard, resolve **Staging access**. Ask about Checkout again. The task is ready to verify, with rollout confirmation still pending. Payments stays blocked on its own security review.

Other questions to try include “What improved search latency?”, “Who owns the support handoff?”, and “Has Checkout shipped?”

[Demo walkthrough](docs/demo-walkthrough.md) · [Runnable release instructions](docs/runnable-release.md) · [Deploy the demo](docs/demo-deployment.md)

## What Sabha AI does

| Capability | Current behavior |
| --- | --- |
| Facilitate or listen | Leads a browser standup by calling on attendees, or quietly records a speaker-attributed transcript. Spoken replies and provider choices are configurable. |
| Capture decisions and blockers | Saves meeting notes against their source utterances. The workspace dashboard shows open blockers, dependencies, recent meetings, and tickets. |
| Answer status questions | Combines current ticket and dependency state with meeting updates in the demo workspace. Answers link back to their sources. |
| Follow up after the meeting | A server worker can notice that tracked dependencies cleared and post one evidence-linked follow-up while the browser is closed. The owner still confirms whether work can resume. |
| Act on request | In the demo, Sabha AI searches and creates issues through simulated Jira and GitLab tools backed by the demo workspace. Creation is retry-safe and capped per run. Creating issues in a real tracker still requires approval. |
| Extend the agent | The CLI supports pluggable tools and read-only Jira queries. Stakeholder delivery is planned. |

## Run the product locally

Python 3.11+ is required. The browser room uses SQLite by default. Set `SARVAM_API_KEY` to enable the default agent, transcription, and speech providers.

```sh
python3 -m pip install -r requirements-web.txt
python3 -m uvicorn sabha.web:app --host 127.0.0.1 --port 8000
```

Open [the browser room](http://127.0.0.1:8000). The product workspace dashboard lives at `/admin` and uses its own Postgres control plane and admin access code. The public demo stores its fictional workspace in a separate SQLite database.

[Room, provider, and workspace setup](docs/local-operations.md) · [Architecture](docs/architecture.md) · [Design and verification checklist](docs/design-checklist.md)

### Open the local workspace admin

Configure the Postgres control plane and issue a workspace access code using the [admin setup](docs/local-operations.md#open-the-local-workspace-admin).

### Audition the room voice

Generate the same meeting lines with multiple Sarvam voices using the [voice audition command](docs/local-operations.md#audition-the-room-voice).

## Verify the build

```sh
python3 -m pip install -e '.[web,test,postgres]' pytest
python3 -m pytest -q
node --test tests/turn-detection.test.mjs tests/room-logic.test.mjs tests/tour-flow.test.mjs tests/realtime-voice.test.mjs tests/room-live.test.mjs tests/fresh-run.test.mjs tests/brand-glyph.test.mjs
```

The test suite covers the browser room, extraction, connector behavior, and retry-safe follow-ups. Workspace tests that need Postgres run when `SABHA_TEST_CONTROL_DSN` points to an isolated test database.

[Development evidence](docs/development-evidence.md) · [Automated verification and releases](.github/workflows/verify.yml)
