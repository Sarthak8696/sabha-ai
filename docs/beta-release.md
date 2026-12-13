# Sabha AI private beta

**Decision on December 3, 2026** — Ready for internal rehearsal with fictional data. Hold shared beta invitations until voice, tenant isolation, and support gates pass. Treat Teams as its own transport pilot.

The [demo walkthrough](demo-walkthrough.md) has a separate keyless launch workflow that focuses on what Sabha AI does after the meeting.

## The 90-second demo

1. Join with your microphone. Sabha AI opens and calls on the first person by name. Pause mid-sentence, then finish the update. Sabha AI waits, saves the blocker, and hands off in one line.
2. While Sabha AI is speaking, say “Actually, that’s blocked on credentials.” It yields, hears the correction, and uses it in its next response.
3. Say “Sabha, draft a Jira ticket for that blocker.” A draft appears beside the transcript with the source excerpt and corrected blocker. Approve it once. The card shows the issue link, and repeating the approval leaves one issue.

Step 1 works in recorded and API tests. Interruption and the ticket workflow are demo release gates. Rehearse with a disposable Jira project and fictional data.

## Release sequence

| When | Work | Exit condition |
|---|---|---|
| Days 1–2 | Rehearse with two speakers and the default Sarvam agent, transcription, and voice. Add timing marks and count interruptions, dropped turns, and silent replies. | Measure Chrome and Safari. Classify failures by capture, turn detection, transcription, agent, or playback. |
| Days 3–7 | Add streaming recognition and early playback. Verify echo-safe interruption and Jira approval retries. Start room authorization and tenant-scoped connector resolution. | Meet voice targets in rehearsal and complete the demo twice against sandbox Jira. |
| Week 2 | Stage with two fictional workspaces. Use Postgres migrations, HTTPS, verified sign-in, room membership, workspace settings, and tenant-scoped connector secrets. | Pass the shared-beta gates. Invite the first workspace, observe two meetings, then invite the second. |
| Following two weeks | Pilot with up to two teams and 5–10 people per team. Run the Teams transport proof with an approved tenant. | Review ten sessions and two feedback calls before expanding. Ask whether teams would use it for another week. |

Dates move with gate results. A blocked Teams lobby does not stop the browser pilot. Microsoft documents tenant controls for approving or blocking external meeting bots. [Microsoft Teams external bot controls](https://learn.microsoft.com/en-us/microsoftteams/join-verification-check)

## Voice and conversation gates

Measure the default Sarvam voice in the browser. Add the `voiceTiming=1` query parameter to the room URL and look for **Sabha AI voice timing** in the developer console after each microphone turn. The trace includes turn detection, queueing, request and playback timing, and an outcome code. The audio and speech requests also report server durations. The browser measures the interval from receiving the last voiced frame to playback start. A listener also needs to verify acoustic latency, interruption, and playback end. Timing records exclude meeting text and audio.

| Scenario | Proposed gate |
|---|---|
| Normal handoff | End of speech to first audible reply at or below 1.8 s p50 and 3.0 s p95 across 30 turns. Measure connector calls separately. |
| Thinking pause | Preserve at least 19 of 20 updates with 1–3 second pauses. Include names, Hinglish, slow speech, background noise, and updates longer than one minute. |
| Interruption and echo | Stop output within 250 ms p95 after deliberate interruption. Capture corrections without duplicate updates or replies to room echo. Test 20 intentional interruptions plus quick acknowledgements on speakers and headphones. |
| Fault recovery | Keep transcript visible on TTS failure. Show what failed, allow replay after recovery, and keep chat-only working. |
| Jira action | Cite a transcript excerpt, record approval, and produce one issue or a visible pending-reconciliation state after a retry. |

First try combining intent and update extraction for the normal standup turn. Keep open-ended requests in the agent tool loop. Compare that path on updates, questions, corrections, and casual mentions, including whether a tool or handoff fires when it should. Then overlap recognition with speech and compare streamed output. Commit text and actions using finalized turns.

## Verified in the repository

- [x] 25 Python tests passed with a temporary Postgres instance, including three workspace-admin tests. Four JavaScript turn-detection tests passed.
- [x] A fictional update stayed open through a 2.68-second thinking pause and submitted once at completion using the real Smart Turn model.
- [x] The live OpenAI API rehearsal generated the opening audio, transcribed a fictional update, recorded its blocker via the agent, and generated the “Lee, you’re up” handoff audio. One run took 2.13 s for opening audio, 4.92 s for transcription and the agent, and 1.71 s for handoff audio. These are server/API timings. The browser waits for the clip before decoding.
- [x] Browser playback was previously verified with a fictional MP3, along with the visible missing-key error.
- [x] Two Postgres workspace records were used to verify admin isolation. Tenant A cannot read or write Tenant B via admin routes. Revocation or a role downgrade removes access. Admin responses omit credential references.
- [x] Browser verification covered signing in, enabling an approved connector, saving an MCP draft, saving meeting defaults and an Entra directory ID, switching between two workspaces, and signing out.
- [x] Verified phase timing in a second live OpenAI API rehearsal. One fictional update took 1.43 s to transcribe, 2.23 s to classify, and 2.15 s for tools and reply. The saved handoff arrived in 5.81 s total. Fetching the MP3 took 1.81 s, including 1.79 s before upstream headers arrived. This measures one server-side sample and excludes mic endpointing and playback.
- [x] Verified Sarvam routing for transcription, the agent loop, and TTS with mocked provider responses. A 65-second WAV was sent in three requests and produced one transcript entry.
- [x] In Chromium, a controlled MP3 fixture started playback 0.27 s after a facilitator turn while the rest of the stream was held for 2.4 s. A fixture mic interrupted playback and reached the room transcript. The full-clip fallback also played. These timings describe the controlled fixture.
- [x] In Chromium, sent an unaddressed typed update in Transcribe, closed every room tab, and restarted Uvicorn with the same SQLite database. The worker persisted one follow-up before any browser request arrived. Reopened the original room and followed the message to the source transcript. The browser proof used a fictional provider fixture and adjusted the test clock.
- [x] Repeated the closed-tab flow with live OpenAI overrides. A fictional WAV generated by `gpt-4o-mini-tts` went through the browser audio endpoint and `gpt-4o-mini-transcribe`. With `gpt-4.1-mini`, Sabha AI extracted and verified the blocker, saved one follow-up after restart, and linked back to the transcript. This exercised the audio upload after capture. Live Sarvam and physical-microphone endpointing need their own checks.
- [x] Verified Postgres on an isolated database with two concurrent worker ticks. The open blocker generated one message. A dashboard-resolved blocker and a transcript resolution queued after the deadline both stayed quiet.
- [ ] Measure the default Sarvam pipeline with live credentials, human speech, browser timing, interruption, and noise checks. The live OpenAI rehearsals above are a separate comparison.
- [ ] Approved idempotent Jira creation, draft citations, and browser/Teams parity.
- [x] Owner/admin workspace library and direct room API isolation for workspace-created browser rooms.
- [ ] Shared-beta participant-scoped room access and database-level isolation. The standalone local demo still supports anonymous rooms.

### Runtime model evaluation

The December 10 blocker extractor rehearsal used `gpt-4.1-mini` with fictional transcripts. A broader run classified 14 of 15 changes as expected. It incorrectly reopened a delay that the speaker said had already cleared. After a prompt adjustment, a focused replay passed eight cases covering that failure, role-play, a real demo blocker, a partial improvement, and planned versus completed resolutions. These are development checks. Evaluate Sarvam on the same fixtures before setting a beta accuracy target.

## Integrations module

Keep the agent runtime independent of administration and transports. On a meeting turn, construct a verified context with workspace, user, room, and event IDs. Resolve tools from that workspace. Recheck policy in the tenant-bound executor on each call, including delegated calls.

1. **Registry** — Store one registration per workspace and name with adapter kind, description, version, endpoint, allowed tool names, and status. A factory owns each adapter. Jira reads, Brave search, and MCP adapters exist for the CLI. Admins can draft registrations. The operator reviews the endpoint and controls credential provisioning before an admin can enable it.
2. **Credentials and outbound calls** — Use per-tenant secret references backed by a secret manager for hosted beta. Resolve them only inside the executor. Start with approved origins and explicit tool lists. Block private or metadata endpoints, revalidate DNS at connection time, and constrain redirects and outbound traffic. Keep arbitrary MCP endpoints in draft until this is tested. [OWASP SSRF prevention guidance](https://cheatsheetseries.owasp.org/cheatsheets/Server_Side_Request_Forgery_Prevention_Cheat_Sheet.html)
3. **Policy** — Separate read and write permissions. Keep public web search off until tenant opt-in, and prevent private meeting content from entering its queries. Add a connection check that reports status without secrets. Record workspace, actor, operation, and outcome.
4. **First write connector** — The Jira draft owns its source excerpt and approved fields. Persist approval and a stable submission key with an outbox record. Reconcile an uncertain outcome before retrying creation. Prioritize other integrations after this workflow passes.

## Workspace administration and identity

FastAPI serves the admin site at `/admin`. It supports workspace switching, the meeting library, manual Teams invitations, connector drafts and enablement, meeting preference drafts, and an Entra directory ID draft. The demo room uses server settings and the CLI consumes enabled registrations.

Use invite-only, verified email sign-in through a maintained identity provider for the shared pilot. Operators can issue eight-hour access codes for internal rehearsal. Keep workspace roles as owner, admin, and member. A room invitation additionally limits the person to a specific room.

Add Microsoft Entra ID with OIDC and allowlisted directories. Validate signature, audience, issuer, expiry, nonce, and tenant. Resolve identities by stable issuer and subject, and require workspace membership after sign-in. Test one allowed directory and one denied directory before enabling SSO. [Microsoft Entra multitenant app registration](https://learn.microsoft.com/en-us/entra/identity-platform/howto-convert-app-to-be-multi-tenant)

## Multitenancy and operations

Start with one deployment and one Postgres instance, optionally RDS, with separate schemas for accounts and integrations, meeting data, and persistent agent memory when needed. Keep the agent behind a Python interface. Keep SQLite for independent local demos. Split deployments when voice or connectors need independent scaling.

- [ ] Add non-null workspace IDs to hosted room, transcript, note, draft, and memory records using tenant-scoped foreign keys and cache keys. Migrate existing records under an explicit workspace or import selected demos. Derive scope from a verified session and membership on each read, write, audio endpoint, and job.
- [ ] Apply Postgres row-level security to hosted tenant-owned tables using transaction-local tenant context and a restricted application role. Test pooled connection reuse, object-ID isolation, and isolation of jobs and connector credentials. [PostgreSQL row-security policies](https://www.postgresql.org/docs/current/ddl-rowsecurity.html)
- [ ] Test access using two workspaces and a third nonparticipant in the same workspace. Verify room invites, transcripts, signed webhook ingestion, and multi-client ordering. Document consent, retention, export, and deletion. Keep raw audio transient.
- [ ] Add workspace usage limits, cost and latency reporting, backups with a restore drill, a provider kill switch, and an operator rollback procedure. Verify per-workspace connector disablement and the chat-only fallback.
- [ ] In an authorized Teams test tenant, verify guest and lobby admission, attributed transcripts, playback, and leave separately from Microsoft SSO.

Defer SCIM, central audit export, extended retention, BYOK, and dedicated infrastructure until pilot adoption warrants them.
