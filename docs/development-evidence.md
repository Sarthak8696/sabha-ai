# Sabha AI development evidence

Sabha AI is a solo project about carrying context from a meeting into the work that follows it. The recurring problem was that a facilitator had to gather status from multiple people, write down blockers, and remember to follow up. The principal workflow follows one of those blockers through a recorded meeting, a change in its prerequisites, and a grounded status answer or follow-up.

## Checkout from blocked to ready to verify

1. **Capture the dependency.** In the fictional Launch review, Priya says, “I can roll out Checkout as soon as Platform grants staging access.” The demo stores the utterance and links Checkout rollout (`REL-218`) to Staging access (`PLAT-71`). Open the dashboard and ask **“What’s the status of the Checkout rollout?”** Checkout is blocked and the answer links to evidence from the run. [Seeded transcript and dependency](../sabha/demo.py#L27) · [Ticket view](../sabha/demo_workspace.py#L25)
2. **Change the recorded state.** Close the meeting tab and resolve **Staging access** from the dashboard. The dashboard ticket moves to **Ready to verify**. The background worker saves one follow-up in the Launch review record with the original blocker excerpt and the resolved prerequisite. It leaves Checkout open and the Payments prerequisite pending. [Resolution endpoint](../sabha/demo_workspace.py) · [Background publisher](../sabha/storage/dependency_followups.py#L108)
3. **Ask what changed.** Ask **“What should the team do next on the Checkout rollout?”** Sabha AI gives the recorded verification step and says the rollout outcome remains unconfirmed. A comparison with Payments cites and reports both branches. [Workspace tools](../sabha/demo_answers.py) · [Browser walkthrough](demo-walkthrough.md)

### The failure and the fix

During the browser rehearsal, the model said, “The team can resume the Checkout rollout now that Platform has granted staging access.” The dashboard recorded a resolution marker. It provided no evidence that credentials had been granted or the rollout had succeeded.

The first release corrected the response when the model returned the exact task ID. A later independent review showed that a missing or incorrect ID could bypass that correction. An intermediate release had the model select workspace facts and the server render the answer. The current release uses live tools to fetch current records and a second model request to write the reply. The server checks submitted citations against the fetched records and discards malformed structured replies. A regression reopens a dependency during the model lookup and verifies that the answer uses the new state. [Answer logic](../sabha/demo_answers.py) · [HTTP regressions](../tests/test_demo_voice.py)

### What the tests establish

| Check | Expected evidence |
| --- | --- |
| Change one workspace | Resolving `PLAT-71` changes the Checkout ticket to **Ready to verify**. A different run cannot read or write that room or replay its speech. [Demo scope tests](../tests/test_demo_voice.py#L67) |
| Wait for every prerequisite | The publisher waits for unresolved prerequisites, preserves transcript evidence, and produces one delivery across concurrent ticks and a restart. [Dependency tests](../tests/test_dependency_followups.py#L39) |
| Publish without a client | The worker produces a persisted follow-up after restart before any browser request arrives. A resolved blocker stays quiet. [Worker tests](../tests/test_proactive_followups.py#L105) |
| Run the workflow | Open the [live workspace](https://sabha-ai-production.up.railway.app/) or use the current repository with the [setup instructions](runnable-release.md) to reproduce the checks. |

## Development lifecycle

| Stage | Decision and result | Codex contribution and evidence |
| --- | --- | --- |
| Understand | Defined the problem as losing track of blockers and their status after a meeting. Separated the need to listen during a call from the need to take initiative later. | Audited the room, connector, and voice paths. Used source research to compare streaming voice and background work. [Voice research](voice-architecture-research.md) |
| Plan | Chose a dashboard-first walkthrough with a real meeting room, scoped questions, evidence-linked status, and a background publisher. Kept live Teams transport as a separate proof. | Turned failure scenarios into a design checklist and an architecture with clear boundaries for speech, tools, and persistence. [Checklist](design-checklist.md) · [Architecture](architecture.md) |
| Build | Implemented browser standup and transcription modes, source-scoped extraction, dependency tracking, and the fictional workspace. | Used parallel sub-agents for provider research, blocker extraction, dependency publication, and independent browser verification. [Workspace](../sabha/demo_workspace.py) · [Publisher](../sabha/storage/dependency_followups.py) |
| Test | Tested transcript durability, a resolver changing only its own run, and exactly one follow-up on replay or restart. Verified both dependency branches in Chromium with the room closed. | Ran Python and JavaScript tests, an isolated Postgres suite, Chromium rehearsals, and a live provider check against fictional input. [Tests](../tests) · [Rehearsal results](demo-walkthrough.md) |
| Review | Found that missing connector tools blocked browser actions, the original player dropped mic audio during playback, and the model overinterpreted a dependency resolution. A separate review showed that a missing or wrong task ID could bypass the status correction, and that the dashboard could show a stale ticket after Resolve. | Ran a read-only Codex review with a high reasoning setting, tested missing and incorrect model routing, and reproduced a dashboard state mismatch. [Voice findings](voice-architecture-research.md) |
| Document | Explained the purpose of the project, the workspace workflow, and how to configure the private product and public demo. | Kept Mermaid diagrams, environment variables, and verified behavior in sync with code. [README](../README.md) · [Operations](local-operations.md) |
| Ship | Packaged a tagged snapshot with a local Uvicorn entry point and setup steps. Each demo run uses independent fictional data. | Prepared release instructions and a post-verify packaging job. [Runnable release instructions](runnable-release.md) · [Workflow](../.github/workflows/verify.yml) |
| Automate | The server observes dependency state independently of the meeting tab. Repository checks exercise Python, JavaScript, and Postgres, and a version tag packages the release after checks pass. | Configured the verification workflow and tested concurrent retry-safe publication. [Worker](../sabha/followups.py) · [Verification workflow](../.github/workflows/verify.yml) |

## Models and reasoning choices

- **Codex development.** The development chat used Codex in the workspace, with delegated read-only research, code review, and paired implementation where tasks were independent. The precise Codex model variants and reasoning effort were not recorded for every session. This record does not assign values retroactively.
- **Independent Codex passes.** On December 13, 2026, three fresh Codex CLI sessions (CLI `0.174.0`) ran against isolated copies of the same [released source commit](https://github.com/Sarthak8696/sabha-ai/commit/391e7eb2c7a2d80d844d110e4c14870a1b1bdcf9). The settings below came from the CLI run headers.

  | Codex pass | Model | Reasoning effort | Why this setting fit |
  | --- | --- | --- | --- |
  | Independent read-only review | `gpt-6.2-sol` | High | Follow a status claim across the model, the domain state, the APIs, the persistence layer, and their tests. Look for paths the existing regression does not exercise. |
  | Independent verification | `gpt-6.2-sol` | Medium | Run defined checks and reproduce the documented workflow in an isolated local workspace. |
  | Evidence review | `gpt-6.2-sol` | Medium | Compare the revised pack with source and release instructions. Assess which claims are reproducible and which still need verification. |

- **Sabha AI defaults.** Sarvam handles the configured agent, recognition, and spoken replies by default, and the providers can be selected independently. Live voice turns on when `OPENAI_API_KEY` is set and uses OpenAI's Realtime model (`gpt-realtime-2.1` by default) over WebRTC in Ask Sabha AI and in the meeting room. [Provider configuration](local-operations.md) · [Live voice](architecture.md#live-voice)
- **Measured runtime rehearsals.** Fictional inputs tested `gpt-4.1-mini` for reasoning, `gpt-4o-mini-transcribe` for recognition, and `gpt-4o-mini-tts` for playback when Sarvam credentials were unavailable in the verification shell. OpenAI measurements do not establish Sarvam latency. A December 10 blocker-extraction rehearsal with `gpt-4.1-mini` classified 14 of 15 changes as expected and wrongly reopened a delay the speaker had said had cleared. After a prompt change, a focused replay of eight cases passed. [Replay script](../scripts/rehearse_demo_questions.py)
- **Model fit.** Free-form speech and questions use a model. Exact source membership, dependency resolution, question caps, task readiness, and retry-safe delivery use application logic. This keeps correctness checks reproducible without paid calls and confines the model to decisions that need language understanding.

## Verification

- **Automated.** The Python and JavaScript suites run in the [verification workflow](../.github/workflows/verify.yml). The commands are in the [README](../README.md#verify-the-build). Tests that need Postgres run when `SABHA_TEST_CONTROL_DSN` points at an isolated database and are skipped otherwise.
- **Typed-question replay.** [`scripts/rehearse_demo_questions.py`](../scripts/rehearse_demo_questions.py) creates a fictional workspace and asks seven questions, two before resolving Staging access and five after. It checks the recorded facts and the required citations, not one wording. After schema-constrained output was enabled, three fresh runs with `gpt-4.1-mini` passed all 21 of 21 checks, and three fresh runs with Sarvam passed all seven checks each. A later Sarvam run passed six of seven: on the Checkout and Payments comparison, the model described Checkout as blocked after staging access had been resolved.
- **Browser.** In isolated Chromium sessions, Resolve and Reopen updated the Checkout ticket at once, a follow-up was saved after the meeting tab closed and each source link opened its transcript excerpt, and the layout fit at 375 CSS px. A fixture microphone stopped playback 121 ms after an interruption began and the interruption reached the transcript.
- **Live voice.** The server, the page's ordering and recovery logic, and the real page were checked with a fake provider and a scripted fake call. A real call was also tried by hand in the meeting room, and the microphone and call worked.
- **Hosted demo.** Two fresh runs on the public HTTPS demo loaded separate fictional workspaces and the private workspace API returned 404. Resolving Staging access with no meeting client connected produced one follow-up, moved Checkout to **Ready to verify**, and left Payments blocked.
- **December 18 verification.** All 216 Python tests passed with an isolated Postgres database and all 84 JavaScript tests passed. The hosted dashboard, tour and live voice client files matched the repository. A fresh hosted workspace answered a Checkout status question with ticket citations and returned an MPEG audio reply over HTTPS.

## Known limits

- **Teams.** The Teams transport (joining a real meeting, the lobby, speaking in the call) has not been run against a real Teams meeting. The browser room and the Attendee client follow the provider's public documentation. [Teams pilot plan](teams-pilot.md)
- **Wording.** The server validates the citations in a free-form reply but not its wording. The comparison miss above is one example. Live voice speaks as it generates, so nothing checks the words before they are heard.
- **Speed.** Reply speed was measured in single runs. On the OpenAI chain, spoken replies began about 4.6 s after the last speech frame in two runs, over the three-second target. Sentence-by-sentence streaming brought the first Sarvam clip to 2.0 s from upload in one run, a figure that excludes microphone end-of-turn detection. Live voice latency has not been measured.
- **Microphones and speakers.** Physical echo cancellation and listening quality on speakers and headphones remain open, along with live Sarvam speech from a physical microphone on the hosted demo.
- **Codex settings.** Some earlier sessions did not record their model and reasoning effort. They are marked unknown, and no value is filled in later.
- **Adoption.** No pilot team has used it yet, so whether it earns a place in a real standup is untested.
