# Sabha AI development evidence

Sabha AI is a solo project about carrying context from a meeting into the work that follows it. The recurring problem was that a facilitator had to gather status from multiple people, write down blockers, and remember to follow up. The principal workflow follows one of those blockers through a recorded meeting, a change in its prerequisites, and a grounded status answer or follow-up.

## Checkout from blocked to ready to verify

1. **Capture the dependency.** In the fictional Launch review, Priya says, “I can roll out Checkout as soon as Platform grants staging access.” The demo stores the utterance and links Checkout rollout (`REL-218`) to Staging access (`PLAT-71`). Open the dashboard and ask **“What’s the status of the Checkout rollout?”** Checkout is blocked and the answer links to evidence from the run. [Seeded transcript and dependency](../sabha/demo.py#L27) · [Ticket view](../sabha/demo_workspace.py#L25)
2. **Change the recorded state.** Close the meeting tab and resolve **Staging access** from the dashboard. The ticket API reports Checkout as **Ready to verify**. Use **Refresh** to see that state in the ticket list. The background worker saves one follow-up in the Launch review record with the original blocker excerpt and the resolved prerequisite. It leaves Checkout open and the Payments prerequisite pending. [Resolution endpoint](../sabha/demo_workspace.py#L77) · [Background publisher](../sabha/storage/dependency_followups.py#L108)
3. **Ask what changed.** Ask **“What should the team do next on the Checkout rollout?”** For a question routed to Checkout’s ready-to-verify state, Sabha AI uses the ticket’s recorded verification step and says the rollout outcome remains unconfirmed. [Status response](../sabha/demo_voice.py#L132) · [Browser walkthrough](demo-walkthrough.md)

### The failure and the fix

During the browser rehearsal, the model said, “The team can resume the Checkout rollout now that Platform has granted staging access.” The dashboard recorded a resolution marker. It provided no evidence that credentials had been granted or the rollout had succeeded.

The model now selects sources and identifies the task for a status question. The server derives readiness from the recorded dependencies and checks that source IDs belong to the run. When the selected task is ready to verify, the server renders the status and next verification step from the recorded task and ticket. The regression deliberately makes the model say **“The rollout has shipped.”** The response still tells the user to verify Checkout and reports the outcome as unconfirmed. This test exercises the routed path. [Answer logic](../sabha/demo_voice.py#L158) · [Fabricated-claim regression](../tests/test_demo_voice.py#L42)

### What the tests establish

| Check | Expected evidence |
| --- | --- |
| Change one workspace | Resolving `PLAT-71` changes the Checkout ticket to **Ready to verify**. A different run cannot read or write that room or replay its speech. [Demo scope tests](../tests/test_demo_voice.py#L67) |
| Wait for every prerequisite | The publisher waits for unresolved prerequisites, preserves transcript evidence, and produces one delivery across concurrent ticks and a restart. [Dependency tests](../tests/test_dependency_followups.py#L39) |
| Publish without a client | The worker produces a persisted follow-up after restart before any browser request arrives. A resolved blocker stays quiet. [Worker tests](../tests/test_proactive_followups.py#L105) |
| Run the reviewed code | The same workflow is packaged in [release v0.1.0](https://github.com/Sarthak8696/sabha-ai/releases/tag/v0.1.0). Download the archive, start the local app, and follow the [setup instructions](runnable-release.md). |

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

### Independent review findings

| Finding | Evidence and acceptance check |
| --- | --- |
| Status depends on model routing | With a valid `REL-218` citation and a null `status_task_id`, a stub’s **“Checkout has shipped”** reached the HTTP response unchanged. The same claim with the matching task ID was corrected. The reviewer reproduced failures with an omitted ID, a public ticket key, and another task’s internal ID. Check these variants, both Checkout and Payments in one answer, and an explicit unknown outcome when shipping evidence is missing. [Answer logic](../sabha/demo_voice.py#L132) |
| State can disagree with prerequisites | The reviewer resolved Checkout while staging access was pending and observed both `resolved` and an open prerequisite. Reopening access during a model call returned the earlier state. Test direct resolution with a pending prerequisite and an in-flight reopen. Verify the response uses current state or identifies the date of the snapshot. [Ticket state](../sabha/demo_workspace.py#L25) · [Answer state](../sabha/demo_voice.py#L132) |
| Source IDs can be valid and irrelevant | A corrected Checkout answer retained a Payments citation in a stub test. The saved follow-up has two transcript source IDs. Its meeting record exposes the downstream source link. Check claim-level citations and expose both excerpts alongside the dated resolution. [Answer citations](../sabha/demo_voice.py#L158) · [Meeting record](../sabha/web_assets/admin-meetings.js#L85) |
| Dashboard shows an outdated ticket after Resolve | A fresh Chromium check showed **Blocked · Priya** on the dashboard while the ticket API returned **Ready to verify**. Using **Refresh** aligned them. Check both Resolve and Reopen in the same tab and assert that Payments stays blocked. [Resolve handler](../sabha/web_assets/admin-dashboard.js#L32) · [Ticket loading](../sabha/web_assets/admin-dashboard.js#L115) |
| A new room blocker takes a shorter path | A newly saved room blocker appeared in the dashboard and raw Q&A excerpts. The seeded dependency workflow used separately tracked tasks. Verify a new blocker and prerequisite from a fresh meeting through resolution, exactly one follow-up with the tab closed, and a sourced status answer. [Demo room mount](../sabha/demo.py#L132) · [Q&A scope](../sabha/demo.py#L169) |

### Remaining verification

The checks cover live typed answers on OpenAI and the fixture-backed voice path. Physical microphone capture with live Sarvam, the three-second voice target, and the hosted HTTPS path require separate verification. Run the same fictional before-and-after cases for each runtime configuration claimed and record correctness, citations, and time to first audio per trial. Historical Codex settings that were never recorded remain unknown.
