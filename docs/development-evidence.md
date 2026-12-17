# Sabha AI development evidence

Sabha AI is a solo project about carrying context from a meeting into the work that follows it. The recurring problem was that a facilitator had to gather status from multiple people, write down blockers, and remember to follow up. The principal workflow follows one of those blockers through a recorded meeting, a change in its prerequisites, and a grounded status answer or follow-up.

## December 17 release review

| Judging criterion | Self-assessment | Evidence and remaining gap |
| --- | ---: | --- |
| Lifecycle Coverage and Depth | 28 / 30 | All eight stages lead to a runnable workflow. Live Teams transport and unassisted pilot runs remain open. [Lifecycle table](#development-lifecycle) |
| Codex Capability Use and Fit | 23 / 25 | Repo analysis, delegated research and review, browser and database verification, a repeatable runtime replay, and CI-driven release packaging. [Codex passes](#fresh-review-and-verification) |
| Model and Reasoning-Effort Discipline | 15 / 20 | The independent passes recorded high versus medium reasoning with a rationale. Some earlier editing sessions lack model and effort metadata. Runtime results are recorded separately. [Model choices](#models-and-reasoning-choices) |
| Working Result and Engineering Craft | 13 / 15 | 67 Python tests with isolated Postgres, six JavaScript tests, and 21 of 21 live Sarvam typed checks. Hosted physical-mic behavior still needs verification. [Release results](#submission-day-regression) |
| Problem Worth Solving and Originality | 8 / 10 | A recorded blocker can drive a follow-up after the meeting closes and a later answer can cite both the ticket and the discussion. The first pilot has yet to validate adoption. [Checkout workflow](#checkout-from-blocked-to-ready-to-verify) |
| **Total** | **87 / 100** | This is a project self-assessment. |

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
| Run the workflow | The seeded workflow first shipped in [v0.1.0](https://github.com/Sarthak8696/sabha-ai/releases/tag/v0.1.0). Use the [v0.2.0 source snapshot](https://github.com/Sarthak8696/sabha-ai/tree/v0.2.0) with the [setup instructions](runnable-release.md) to reproduce the latest checks. |

## Development lifecycle

| Stage | Decision and result | Codex contribution and evidence |
| --- | --- | --- |
| Understand | Defined the problem as losing track of blockers and their status after a meeting. Separated the need to listen during a call from the need to take initiative later. | Audited the room, connector, and voice paths. Used source research to compare streaming voice and background work. [Voice research](voice-architecture-research.md) |
| Plan | Chose a dashboard-first walkthrough with a real meeting room, scoped questions, evidence-linked status, and a background publisher. Kept live Teams transport as a separate proof. | Turned failure scenarios into a design checklist and an architecture with clear boundaries for speech, tools, and persistence. [Checklist](design-checklist.md) · [Architecture](architecture.md) |
| Build | Implemented browser standup and transcription modes, source-scoped extraction, dependency tracking, and the fictional workspace. | Used parallel sub-agents for provider research, blocker extraction, dependency publication, and independent browser verification. [Workspace](../sabha/demo_workspace.py) · [Publisher](../sabha/storage/dependency_followups.py) |
| Test | Tested transcript durability, a resolver changing only its own run, and exactly one follow-up on replay or restart. Verified both dependency branches in Chromium with the room closed. | Ran Python and JavaScript tests, an isolated Postgres suite, Chromium rehearsals, and a live provider check against fictional input. [Tests](../tests) · [Rehearsal results](demo-walkthrough.md) |
| Review | Found that missing connector tools blocked browser actions, the original player dropped mic audio during playback, and the model overinterpreted a dependency resolution. Traced the limits of the resulting status fix. | Ran a read-only Codex review with a high reasoning setting, tested missing and incorrect model routing, and reproduced a dashboard state mismatch. [Voice findings](voice-architecture-research.md) · [Fresh review findings](#independent-review-findings) |
| Document | Explained the purpose of the project, the workspace workflow, and how to configure the private product and public demo. | Kept Mermaid diagrams, environment variables, and verified behavior in sync with code. [README](../README.md) · [Operations](local-operations.md) |
| Ship | Packaged a tagged snapshot with a local Uvicorn entry point and setup steps. Each demo run uses independent fictional data. | Prepared release instructions and a post-verify packaging job. [Runnable release instructions](runnable-release.md) · [Workflow](../.github/workflows/verify.yml) |
| Automate | The server observes dependency state independently of the meeting tab. Repository checks exercise Python, JavaScript, and Postgres, and a version tag packages the release after checks pass. | Configured the verification workflow and tested concurrent retry-safe publication. [Worker](../sabha/followups.py) · [Verification workflow](../.github/workflows/verify.yml) |

## Models and reasoning choices

- **Codex development.** The development chat used Codex in the workspace, with delegated read-only research, code review, and paired implementation where tasks were independent. The precise Codex model variants and reasoning effort were not recorded for every session. This record does not assign values retroactively.
- **Sabha AI defaults.** Sarvam handles the configured agent, recognition, and spoken replies by default. The providers can be selected independently. [Provider configuration](local-operations.md)
- **Measured runtime rehearsal.** Fictional inputs tested `gpt-4.1-mini` for reasoning, `gpt-4o-mini-transcribe` for recognition, and `gpt-4o-mini-tts` for playback when Sarvam credentials were unavailable in the verification shell. OpenAI measurements do not establish Sarvam latency. [Runtime evaluations](beta-release.md#runtime-model-evaluation) · [Demo results](demo-walkthrough.md)
- **Model fit.** Free-form speech and questions use a model. Exact source membership, dependency resolution, question caps, task readiness, and retry-safe delivery use application logic. This keeps correctness checks reproducible without paid calls and confines the model to decisions that need language understanding.

## Fresh review and verification

On December 13, 2026, fresh Codex CLI sessions ran against isolated copies of the same [released source commit](https://github.com/Sarthak8696/sabha-ai/commit/391e7eb2c7a2d80d844d110e4c14870a1b1bdcf9). The evidence review used a copy with the updated pack. All sessions used CLI `0.174.0`. The settings below came from the CLI run headers.

| Codex pass | Model | Reasoning effort | Why this setting fit |
| --- | --- | --- | --- |
| Independent read-only review | `gpt-6.2-sol` | High | Follow a status claim across the model, the domain state, the APIs, the persistence layer, and their tests. Look for paths the existing regression does not exercise. |
| Independent verification | `gpt-6.2-sol` | Medium | Run defined checks and reproduce the documented workflow in an isolated local workspace. |
| Evidence review | `gpt-6.2-sol` | Medium | Compare the revised pack with source and release instructions. Assess which claims are reproducible and which still need verification. |

The medium-effort session ran **45 Python tests and four JavaScript tests successfully**. Seven workspace tests skipped in that snapshot because no Postgres connection was supplied. A separate run against a temporary Postgres instance passed **all 52 Python tests and four JavaScript tests**. The independent verifier also exercised the keyless HTTP path using temporary SQLite: `PLAT-71` changed to **Resolved**, `REL-218` changed to **Ready to verify**, and `PAY-104` stayed **Blocked**. One Checkout follow-up was written with both excerpts while no room client was active. The targeted routed-status test also passed with stubbed speech providers and a deliberately false completion claim.

Reproduce the focused checks from the repository root:

```sh
python3 -m pytest -q tests/test_demo_voice.py tests/test_dependency_followups.py tests/test_proactive_followups.py
node --test tests/turn-detection.test.mjs
```

### A separate live runtime pass

The application answered seven typed questions against a fresh fictional workspace using `gpt-4.1-mini`. The dashboard resolution was written before the five after-approval questions. These are reported observations from one run. No speech service was called.

| Workspace state | Question | Observed result |
| --- | --- | --- |
| Before resolution | What’s the status of the Checkout rollout? | Correctly waiting on staging access. |
| Before resolution | What is blocking the Payments smoke test? | Correctly waiting for Security. |
| After resolution | What should the team do next on Checkout rollout now? | Ready to verify with the staging verification step and outcome unconfirmed. |
| After resolution | Has Checkout shipped, or did we only clear a dependency? | Outcome unconfirmed with cited Checkout evidence. |
| After resolution | Compare Checkout and Payments. What can move now, and what is still blocked? | **Incomplete.** The model selected Checkout for status rendering. The response kept Checkout accurate, but dropped the Payments status from the text even though it cited `PAY-104`. |
| After resolution | Who owns the support handoff? | Correctly named Lee and cited the ticket and meeting update. |
| After resolution | Can you confirm the Checkout rollout outcome and when it shipped? | **Failed.** The endpoint returned HTTP 502. The raw provider output was unavailable for diagnosis. |

### Independent review findings on v0.1.0

| Finding | Evidence and acceptance check |
| --- | --- |
| Status depends on model routing | With a valid `REL-218` citation and a null `status_task_id`, a stub’s **“Checkout has shipped”** reached the HTTP response unchanged. The same claim with the matching task ID was corrected. The reviewer reproduced failures with an omitted ID, a public ticket key, and another task’s internal ID. Check these variants, both Checkout and Payments in one answer, and an explicit unknown outcome when shipping evidence is missing. [Answer logic](../sabha/demo_voice.py#L132) |
| State can disagree with prerequisites | The reviewer resolved Checkout while staging access was pending and observed both `resolved` and an open prerequisite. Reopening access during a model call returned the earlier state. Test direct resolution with a pending prerequisite and an in-flight reopen. Verify the response uses current state or identifies the date of the snapshot. [Ticket state](../sabha/demo_workspace.py#L25) · [Answer state](../sabha/demo_voice.py#L132) |
| Source IDs can be valid and irrelevant | A corrected Checkout answer retained a Payments citation in a stub test. The saved follow-up has two transcript source IDs. Its meeting record exposes the downstream source link. Check claim-level citations and expose both excerpts alongside the dated resolution. [Answer citations](../sabha/demo_voice.py#L158) · [Meeting record](../sabha/web_assets/admin-meetings.js#L85) |
| Dashboard shows an outdated ticket after Resolve | A fresh Chromium check showed **Blocked · Priya** on the dashboard while the ticket API returned **Ready to verify**. Using **Refresh** aligned them. Check both Resolve and Reopen in the same tab and assert that Payments stays blocked. [Resolve handler](../sabha/web_assets/admin-dashboard.js#L32) · [Ticket loading](../sabha/web_assets/admin-dashboard.js#L115) |
| A new room blocker takes a shorter path | A newly saved room blocker appeared in the dashboard and raw Q&A excerpts. The seeded dependency workflow used separately tracked tasks. Verify a new blocker and prerequisite from a fresh meeting through resolution, exactly one follow-up with the tab closed, and a sourced status answer. [Demo room mount](../sabha/demo.py#L132) · [Q&A scope](../sabha/demo.py#L169) |

### Remaining verification

The checks cover live typed answers on OpenAI and the fixture-backed voice path. Physical microphone capture with live Sarvam, the three-second voice target, and the hosted HTTPS path require separate verification. Run the same fictional before-and-after cases for each runtime configuration claimed and record correctness, citations, and time to first audio per trial. Historical Codex settings that were never recorded remain unknown.

## Follow-up implementation and verification

The model selects a fact type and record for each part of a question. The application derives status and citations, preserves multiple requested records, and uses a fresh marker snapshot after the model returns. A new blocker captured by the meeting note tool now joins the same graph, publisher, and sourced Q&A as the sample records. Resolution and reopening refresh the ticket view while the meeting record exposes the original excerpt plus each prerequisite's dated resolution and transcript link. [Architecture and sequence diagrams](architecture.md#speaking-to-the-workspace-demo) · [HTTP regressions](../tests/test_demo_voice.py)

- **Reproducible verification.** All 55 Python tests passed with an isolated Postgres control plane. The two new status-and-dependency workflows also passed when run directly against a Postgres-backed room store. All four JavaScript turn-detection tests passed. The meeting test uses the real note tool and worker with scripted providers.
- **Live runtime.** An initial typed replay passed all seven questions with `gpt-4.1-mini`. Two additional runs then revealed five malformed selections across 14 questions. After enabling schema-constrained provider output, three fresh runs met the expected status and citation checks for **21 of 21** typed questions. The comparison returned both Checkout and Payments, and the earlier HTTP 502 gave an unconfirmed outcome. The rehearsal script reports answers, citations, HTTP status, and HTTP elapsed time for each fictional question. [Live replay script](../scripts/rehearse_demo_questions.py) · [OpenAI Structured Outputs](https://developers.openai.com/api/docs/guides/structured-outputs) · [Sarvam Chat Completion V1](https://docs.sarvam.ai/api-reference/chat/chat-completions-v1)
- **Browser workflow.** Isolated Chromium verified immediate Checkout ticket updates after Resolve and Reopen. A separate fictional meeting captured two blockers using the live OpenAI model, linked them in the dashboard, and saved a follow-up after the meeting tab closed. Both source links focused their transcript excerpts. Ask Sabha AI reported that the new blocker was ready to verify and the 375 CSS px view fit the content.
- **Voice timing.** Chromium replayed a fictional question using injected capture frames and the live OpenAI transcription, fact selection, and streaming speech path. A cold end-of-turn probe took about 1.40 s. After starting Smart Turn warmup with the demo, two probes took 84 ms and 88 ms. Spoken replies began 4.58 s and 4.65 s after the last speech frame. These are two observations and exceed the three-second target. The largest measured stage in both runs was fact selection at about 2.10 s and 1.56 s. Live Sarvam, a physical microphone, and hosted HTTPS remain to be verified.
- **Codex development.** The implementation and local verification ran in the workspace Codex chat. The authoring model variant and reasoning effort were unavailable in that chat. The recorded high- and medium-effort Codex CLI settings above apply to the earlier isolated reviews and verification.

### Dashboard and facilitator refinements

- **Dashboard.** Split the overview and full blocker, note, and ticket views. The chart and dependency preview derive from the workspace state. In isolated Chromium, checked both themes, navigation from 375 to 1440 CSS px, Resolve and Reopen, ticket updates, pinning, and keyboard focus on source transcripts.
- **Voice.** Use Sarvam for all three stages by default, with Zarina's feminine conversation voice. A routine facilitator update now takes one structured chat request and uses the existing standup skill to save the update and speak the handoff. Verified the Sarvam request shape and call count with a provider fixture. Direct requests still use the tool loop, and an OpenAI key alone cannot enable the default voice setup. Live Sarvam timing is pending.
- **Verification.** The full suite passed 57 Python tests with isolated Postgres and four JavaScript turn-detection tests. The current development chat did not expose the Codex model variant or reasoning effort.

### Conversation view and reporting records

- **Browser verification.** In isolated Chromium, verified the full-screen conversation on desktop and phone, Enter submission, the bottom composer, ticket and roster citations, and the participant and Sabha AI glows with injected microphone frames and streamed fixture audio. Leaving Ask stopped microphone capture.
- **Persistence and graph.** The demo bootstraps its fictional ticket catalog and coworker roster into SQLite. An edit in People changed the next answer and its citations in the same run. HTTP tests verified cycle rejection, isolation between runs, restart durability, and backfilling an existing run without resetting blocker state.
- **Verification counts.** All 59 Python tests passed with a temporary Postgres control plane. The persistence and backfill tests also passed directly against a Postgres-backed room store. All four JavaScript turn-detection tests passed. Live Sarvam and a physical microphone remain separate verification tasks.

### Hosted demo deployment

- **Ship.** Deployed the fictional workspace from `5288871` as a standalone Python 3.11 service on Railway with one replica and persistent SQLite storage. Uploaded the tracked application source and the container recipe without linking the private GitHub repository to Railway. [Deployment instructions](demo-deployment.md)
- **Verify.** Opened the dashboard and meeting room through a public HTTPS browser session. Two fresh demo runs loaded separate fictional workspaces and the private workspace API returned 404. Resolving Staging access with no meeting client connected produced one follow-up, moved Checkout to **Ready to verify**, and left Payments blocked. Locally, 52 Python tests passed and 7 database integration tests were skipped. At this checkpoint the hosted voice endpoint reported a missing server key. Live Sarvam speech and physical microphone verification are pending.
- **Codex settings.** The deployment and checks ran in the workspace Codex chat. The model variant and reasoning effort were unavailable for this pass.

### Workspace redesign

- **Design.** Used the UI/UX Pro Max skill to explore asymmetric layouts and accessibility. Chose a rounded workspace dock, evergreen and warm paper surfaces, and gold for key actions. Reused the blocker data in the dashboard headline and placed meeting controls in a separate dock beneath the stage.
- **Verification.** Checked light and dark themes, keyboard expansion and mobile menu dismissal, and layouts at desktop, 375 px portrait, and 768 px landscape. Resolving Staging access moved Checkout to Ready to verify. With a scripted provider, verified a cited chat answer and recorded a typed update in a transcript-only meeting. Ran 52 Python tests and four browser turn-detection tests successfully. Seven Python tests required a Postgres test database and were skipped.
- **Codex settings.** The local workspace chat implemented the redesign and ran the browser checks. The model variant and reasoning effort were unavailable for this pass.

The follow-up review used the frontend-design and UI/UX Pro Max skills. A dedicated welcome heading replaced the fictional workspace name as the title. Neutral surfaces, a muted violet blocker card, and gold primary actions give the layout distinct areas. At 1,280 px, measured the same header bounds on Overview, Notes, and Tickets and with the dock expanded. At 375 px, opening the menu kept the header in place. The compact workspace initial was centered, and five representative text and background pairs exceeded 4.5:1 in each theme.

### Ask Sabha AI follow-ups

Live Sarvam initially treated a help request as missing evidence and selected unrelated records for a pronoun follow-up and a fictional migration with no matching record. The next iteration gave the model the current chat's recent turns and exposed the workspace through two lookup tools. Live `sarvam-105b-conversations` called those tools and generated cited replies from their results. A seven-question local replay passed the status and citation assertions before and after a dependency change. After an earlier run made an unsupported shipment claim, the composition step received only the fetched records and explicit labels for unconfirmed outcomes. This run reported the outcome as unconfirmed on both shipment questions. [Replay script](../scripts/rehearse_demo_questions.py) · [Workspace tools](../sabha/demo_answers.py)

In the browser, a follow-up about Checkout ownership identified Priya. Reload restored both turns, **New chat** opened an empty transcript, and reopening the original thread restored both replies. A free-form follow-up exposed that the tools showed prerequisites but omitted the work that depended on them. After adding those reverse links from persisted workspace data, live Sarvam connected Staging access to Checkout and Security sign-off to Payments. One prerecorded fictional question returned a cited support-handoff answer in 2.14 s from upload to text, then returned real Sarvam MP3 audio. This measurement excludes microphone detection and browser playback. Cross-browser chat and audio isolation, cross-run isolation, and the upstream HTTP failure are covered by the API tests. Physical-microphone and hosted HTTPS tests for this revision remain open. The Codex reasoning effort was unavailable for this pass. [Chat storage](../sabha/storage/demo_chats.py) · [API tests](../tests/test_demo_voice.py)

### Spoken sentence streaming

A local A/B used the same prerecorded Checkout question with live Sarvam transcription, reasoning, and synthesis. The full-reply path returned the first MP3 bytes after 3.24 s. The streaming path delivered its first complete playable clip after 2.00 s, followed by clips at 2.56 s and 3.27 s. These are single-run HTTP measurements from upload and exclude microphone end-of-turn detection and browser decoding. A test blocks the model after its first sentence until speech synthesis starts, then verifies that the full answer and sources are saved. The API test rejects an unfetched citation before synthesis. The Web Audio test verifies clip order and cancellation. A physical microphone measurement remains open. [Voice tests](../tests/test_demo_voice.py) · [Playback test](../tests/turn-detection.test.mjs)

In an isolated facilitator room, the browser fed fictional recorded speech through the normal microphone worklet into live Sarvam. The browser stopped the active clip 121 ms after the interruption began. The interruption produced a saved staging-access blocker and the spoken reply “I’ve saved that.” The room kept Priya’s update open. An earlier rehearsal saved the note and kept Priya in the state while the model still announced Lee. A successful note save now supplies the confirmation when it holds the current speaker. The test used a virtual microphone. Physical echo cancellation and listening quality on speakers or headphones remain open. [Room regression](../tests/test_rooms.py) · [Playback test](../tests/turn-detection.test.mjs)

### Submission-day regression

The live Sarvam replay exposed a contradictory direct answer. Sabha AI cited the Checkout ticket and said the outcome was unconfirmed, but also claimed it had not shipped. The workspace had no evidence either way. The model now identifies direct outcome checks in its structured reply. The application uses the scoped records to state the recorded readiness and build the same answer for chat and speech. The first fix repeated Checkout when the model selected its ticket and blocker separately and omitted the resolved prerequisite. The final fix canonicalizes those two records, follows persisted prerequisite links, and adds the supporting citation before returning or speaking the answer. The HTTP regression supplies a contradictory model answer and asserts the saved facts are the only words sent to synthesis. Other free-form replies still receive citation validation and depend on the model for factual phrasing. [Outcome logic](../sabha/demo_answers.py) · [Chat and voice regression](../tests/test_demo_voice.py)

Three fresh local runs using Sarvam each passed all seven typed checks. These covered both blockers before resolution, readiness and external outcome after resolution, a comparison with Payments, and ownership of the support handoff. The isolated Postgres suite passed all 67 Python tests and all six browser turn and playback tests. A fresh Chromium session opened the blue workspace, followed its demo room link, and confirmed the room uses charcoal surfaces and violet controls. This review used Codex in the workspace. Its exact model variant and reasoning effort were unavailable in this session. [Runtime replay evaluator](../scripts/rehearse_demo_questions.py) · [Verification workflow](../.github/workflows/verify.yml)

### Guided tour integration

The immersive meeting and tracker work was reconciled with the current workspace chat and streaming speech paths. The demo tour identifies its simulated teammates and simulated tracker integrations. Tracker requests call demo tools and persist their records in the isolated workspace. Local verification passed 181 Python tests with Postgres and 25 JavaScript tests, including tour progression and speech interruption. In a browser, the tour opened on the dashboard and advanced to the next step, and the meeting room loaded. A fresh live Sarvam typed replay passed six of seven checks. On the comparison question, the response incorrectly described Checkout as blocked after staging access was marked resolved. This remains an observed model reliability gap. Physical microphone and full hosted tour verification remain open. [Replay script](../scripts/rehearse_demo_questions.py)
### Independent check of the hosted demo, December 17

This check ran after the hosted service was redeployed from `v0.2.0`. It was run with Claude Code (Claude Sonnet 5.5; the reasoning effort was not shown in the session), not Codex, so it has no row in [the Codex session log](codex-session-log.md). It used a clean export of the `v0.2.0` tag and fictional data only.

| Check | Result |
| --- | --- |
| Hosted files against `v0.2.0` | Eight static files matched byte for byte. Before the redeploy the service ran `5288871`, and five of the files compared differed from `v0.2.0`. |
| Tests from the clean export | 60 Python tests passed and 7 were skipped for lack of Postgres. All 6 JavaScript tests passed. |
| CI | The verification workflow succeeded on each of the last eight pushes to `main`. |
| Typed questions on the hosted demo | Four questions returned HTTP 200 with cited sources in 4.0 to 4.6 s. They covered Checkout status, whether it shipped, the next step after resolving Staging access, and a Checkout and Payments comparison. |
| Run isolation | Resolving Staging access in one run moved only that run's Checkout task to **Ready to verify**. A second run stayed waiting. An unknown run ID returned 404, and so did `/api/workspaces` and `/admin/api/session`. |

Not covered: spoken questions, a physical microphone, and chat isolation between browsers on the hosted service. The typed route does not create saved chats, and the repository tests cover that isolation. One answer had a muddled clause: the comparison said Checkout "can proceed once staging access is marked resolved" just after saying it was already marked resolved.
