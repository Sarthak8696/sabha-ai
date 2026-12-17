# Conversation history, transcripts, and follow-up

## Current baseline

The CLI stores completed exchanges as formatted text in SQLite. Compaction builds a shorter context for the agent and keeps the original exchange rows. The CLI gets the speaker name from its arguments. It does not capture meeting transcripts or verify speaker identity.

The local browser room stores structured chat and finalized microphone transcripts with stable event IDs, order, and selected participant IDs. It uses SQLite by default and supports a Postgres room schema. Workspace-scoped storage and verified participant identity are still needed for a hosted pilot.

## Conversation history and transcripts

- [ ] Store complete chat and finalized meeting utterances as structured records. Start with workspace ID, session ID, stable event ID, source, speaker ID when available, display name, text, and order or timestamps. Use the same read interface for browser and Teams. Keep provider-specific fields in the adapter or optional metadata.
- [ ] Record participant contributions even when nobody addresses Sabha AI. Save finalized transcript segments and deduplicate provider retries. Keep partial speech recognition results transient until finalized.
- [ ] Use provider participant IDs when available and map them to the meeting roster. In the browser, use the participant associated with the input stream. When attribution is uncertain, show an unknown speaker or a label such as Speaker 2. Allow corrections and keep the original attribution traceable.
- [ ] Verify Teams attribution with separate devices and then two people sharing one microphone. Preserve the provider's participant or device label and show it as reported when the actual speaker is uncertain.
- [ ] Evaluate meeting-local speaker diarization for shared microphones. Let a reviewer assign an utterance or speaker label to a participant and undo the correction. Check which labels Teams Rooms can pass through before adding a separate diarization provider.
- [ ] Evaluate opt-in speaker enrollment across meetings. Use workspace-scoped speaker embeddings from consented samples, leave uncertain matches unidentified, and allow deletion. Transcript corrections alone do not enroll a speaker.
- [ ] Show the transcript in order and let users open the source excerpt for any decision, blocker, or report finding. Test two people with the same display name, overlapping speech, out-of-order delivery, and one unidentified speaker.
- [x] Open a workspace room from the meeting library, save its transcript and notes, and deny cross-workspace room access.
- [ ] Scope transcript access and retention to the workspace. Decide how deletion propagates to summaries and other derived artifacts before storing real pilot data. Make raw audio retention a separate decision.

## Summaries and agent context

- [x] Add a room-scoped scratchpad that the agent can write and read across turns. Keep it separate from public notes and transcript responses. Test persistence and room isolation.
- [ ] Generate meeting summaries, blockers, decisions, or reports on request from the underlying conversation. Record the transcript version or range used and link findings to utterance IDs. Allow regeneration after a correction.
- [ ] Keep the agent’s compacted context as a derived view for long sessions. Preserve full history independently so a summary can be rebuilt and a transcript can be inspected without relying on the rolling digest.

## Voice POCs

See [the voice architecture research](voice-architecture-research.md) for the code review, documented reference architectures, and test scenarios.

- [x] Prove Sabha AI can initiate a chat update without a new request or an open browser. In Chromium, an unaddressed fictional update in Transcribe led to one evidence-linked follow-up after all room tabs closed and the server restarted. API tests verify retry deduplication, workspace isolation, and silence for a resolved blocker.
- [ ] Compare the completed-turn browser path with a streaming Sarvam session on a direct, no-name follow-up that corrects an in-flight read-only ticket lookup. Verify that the browser gets the approved workspace tool and that an unrelated side conversation stays silent. Use GPT-Live as a comparison if available.
- [x] With proactive follow-ups enabled, commit the final speaker-attributed transcript and worker job before the reply model call. Verified transcript durability through a reply failure and a retry of failed silent extraction.
- [x] Verify that the browser can start streaming playback before the entire MP3 arrives and use full-clip playback when streaming is unavailable. Passed in Chromium with a delayed fictional audio stream.
- [x] Keep the browser mic active during playback. Verified that a fixture microphone stopped Chromium output and its utterance reached the room transcript. Live echo and interruption timing remain a separate check.
- [ ] Configure proactive review intervals and recipients per workspace. The proof uses a server environment flag and publishes to the original room's Follow-ups panel.
- [x] Publish an evidence-linked follow-up when all tracked prerequisites clear. Verified no early message, one delivery under concurrent retry, suppression when a prerequisite is reopened, and workspace isolation in SQLite and Postgres.
- [x] Provide an audition command for Zarina, Simran, Roopa, and an optional Hinglish persona. Verify comparable requests, pace and temperature controls, and overwrite protection with mocked Sarvam. Live listening is pending.
- [x] Use Sabha AI’s feminine persona and Zarina's Sarvam voice by default. Verify that an OpenAI key alone cannot enable voice under the default provider settings.
- [x] Route a routine facilitator update and extract its blocker with one structured model request. Verify the next speaker is called without repeating the update, invented blocker excerpts are discarded, and addressed actions still use the tool loop. Measure the acoustic improvement with live Sarvam and a physical microphone.
- [x] Verify the browser meeting modes with typed turns. Facilitator opens from confirmed attendance, calls on participants, advances after silence, and leaves missing updates open. Transcribe saves notes without posting a reply. The silence scheduler was verified through room API events.
- [ ] Verify the facilitator timer with a real microphone, including that a participant beginning to speak cancels a pending handoff. Verify the opening and handoffs with live Sarvam playback.
- [x] Verify that starting the browser room unlocks automatic audio playback. A fictional MP3 played through the browser, and a simulated missing Sarvam key was shown beside the stage.
- [x] Expose voice processing durations and verify transcription, intent, tools and reply, and TTS header timing in a live OpenAI rehearsal.
- [x] Verify Sarvam as the default for agent, speech recognition, and playback through the room API using mocked responses. Test long WAV transcription and an explicit OpenAI transcription override.
- [ ] Start a standup by saying “Sabha AI, run the standup” in the browser and, once transport is verified, in Teams. Route the finalized, speaker-attributed request to the same skill used by typed input. Verify that casual mentions and echoed bot speech leave the standup idle, and that a spoken request works with chat-only replies.
- [ ] Verify that a browser room stays listening after the first turn and that silence automatically submits each utterance without any extra button press. Compare streaming speech-to-text and partial captions against the current per-turn transcription when measuring response latency. Keep the original-language transcript and treat translated views as optional derived output.
- [x] Generate one fictional standup reply through a live TTS API. OpenAI `gpt-4o-mini-tts` returned an MP3 on November 29, 2026. In this single request, the first byte arrived in 1.27 seconds and download completed in 2.25 seconds. Audible playback timing still needs measurement.
- [ ] Compare Sarvam Bulbul v4 Flash with the OpenAI voice on identical lines, including Indian names, Jira keys, and Hinglish. The CLI supports Sarvam streaming playback. Live comparison requires a Sarvam API key.
- [ ] Compare Sarvam's conversation voice and ElevenLabs Flash on the same handoff, with live credentials and a listener. Test Teams playback separately.
- [x] Replay fictional audio through browser turn detection and the real Smart Turn v3.2 endpoint. It kept listening through a 2.68-second mid-sentence pause and submitted one turn at completion. Automated tests also cover ignoring an outdated prediction and falling back after five seconds.
- [ ] Check Smart Turn with live speakers and compare completion delay and interruptions across accents and speaking styles.
- [ ] Verify intentional interruptions stop audible playback. Resume after a false interruption if the original reply still applies. Use the new input to revise the remaining reply when the speaker corrects it.
- [ ] Test whether a listener’s quick acknowledgement leaves Sabha AI’s playback alone. Separately test whether Sabha AI’s own brief acknowledgement feels natural without taking the floor. Keep agent acknowledgements off by default in group meetings until tested.

## Workspace administration and beta

- [x] Verify owner/admin access, workspace switching, per-workspace meeting preferences and Entra drafts, connector registration drafts, and enablement of reviewed connectors. Test isolation and revocation against real Postgres.
- [x] Verify the redesigned admin sidebar, workspace overview, and persistent system/light/dark appearance. Test workspace switching, connector enablement, saved defaults, and mobile navigation in the browser.
- [x] Verify the December 5 browser redesign with fictional Postgres data. Check both admin themes, access-code error feedback, the meeting library and note source links, Calendar, and mobile navigation. Check that the room opens a chat-only standup, switches tabs with the keyboard, collapses its meeting panel, and lets a participant leave. Verify the layouts at 375, 768, 1024, and 1440 CSS px.
- [x] Verify the compact overview and plum-and-rose palette in both admin themes. Use warm gold for the primary action. In the browser, check that opening a meeting form moves the highlight to its submit button and that composing a chat message in a joined room highlights Send.
- [x] Verify the shared control symbols on desktop and at 375 CSS px. The appearance picker shows only a monitor, sun, and moon, with accessible names and keyboard selection. The primary gold buttons brighten and gain a soft glow on pointer hover in the admin and room.
- [x] Verify that browser pages and unversioned assets revalidate on reload. Checked the open local admin tab after a stale lime design and verified the gold hover glow and symbol-only appearance picker.
- [x] Verify that the desktop admin starts with an icon rail and remembers expansion. Check pointer and keyboard labels, Escape dismissal, labeled phone navigation, and opening a transcript and its notes directly from Recent meetings with fictional data.
- [x] Verify the workspace dashboard with recorded blockers, pinned notes, and explicit dependencies. Resolve and reopen a blocker, link and unlink two open blockers, and jump to the source transcript entry. Verify tenant isolation, retry safety, and dashboard rendering down to 320 CSS px.
- [x] Give the dashboard a brief overview and separate blocker, note, and ticket views. Verify the blocker chart uses live workspace counts, Resolve and Reopen update tickets, pin and unpin update notes, and source links focus the transcript. Check keyboard navigation and both themes from 375 to 1440 CSS px in Chromium.
- [x] Give Ask Sabha AI a full-screen conversation, a bottom composer, and a prominent gold microphone. Verify keyboard submission, citations, mobile layout, and both speech glows against injected browser audio and a local playback fixture. Honor reduced motion.
- [x] Keep drafts and example questions usable when providers are unavailable. Verified that Send and the microphone focus the specific Sarvam setup message and preserve the draft in Chromium without requesting microphone permission.
- [x] Persist demo tickets and reporting lines. Verify an edit in People changes the next sourced answer, relationship cycles are rejected, a second workspace stays separate, and the data survives restart. Verify that existing runs get the new records without changing their blocker state.
- [x] Verify recent Jira ticket rendering with fictional responses from an approved, enabled workspace connector. Verify the live connection in a pilot workspace once Jira credentials are configured.
- [x] Verify that the top-left waveform plays once on page load and settles on desktop and mobile. Check that the gold meeting library button uses dark text and icons in dark mode.
- [ ] Add verified invite-only sign-in for real pilot users and use room membership to authorize every hosted meeting route.
- [ ] Activate Microsoft Entra SSO through an app registration and verified OIDC callback. Test an allowed and denied directory. Track Teams bot admission separately.
- [x] Store workspace-scoped Teams invitations with a validated join link and local-time display.
- [ ] Verify visible Teams attendance and transcript ingestion before linking an Outlook calendar or acting on meeting chat mentions. Follow the [Teams pilot plan](teams-pilot.md).
- [ ] Apply workspace preferences and approved connector policies to the meeting runtime. Use a tenant-bound executor and credential references managed outside the browser.
- [ ] Pass the voice latency, interruption, ticket approval, and tenant-isolation gates in the [private beta plan](beta-release.md).
- [x] Rehearse the keyless launch demo in isolated Chromium. Both dependency choices worked with the meeting tab closed, the other task stayed blocked, and the link focused the original excerpt. Checked layout and accessible control names at 375 CSS px.
- [x] Reuse the workspace dashboard for an isolated fictional launch. Verify seeded notes and tickets, run-scoped room access, and ticket readiness changing after a dashboard resolution.
- [x] Use one readiness projection for the ticket list and answers. Verify invalid model replies fail safely, comparisons retain both tickets with their own evidence, and reopening a prerequisite during the model's lookup changes the answer.
- [x] Run a new Transcribe meeting through source-backed note capture, dashboard dependency linking, prerequisite resolution, exactly one follow-up, and grounded Q&A. Verify cycle rejection, run isolation and retry safety with temporary state and scripted providers.
- [x] Rehearse new blocker capture and linking in Chromium with live OpenAI, close the room before resolving, open both evidence links, and ask about the new blocker. Check that the overview and ticket list stay in sync and that long source labels fit on mobile.
- [x] Replay seven fictional status and ownership questions over three fresh OpenAI runs after enabling provider-side schema validation. Record an equivalent Sarvam replay when credentials are available.
- [x] Measure the voice stages in Chromium and warm Smart Turn for the voice-enabled demo. Verified the server timing headers and streamed playback with injected audio and live OpenAI.
- [x] Verify the dashboard-to-meeting flow over public HTTPS. Confirm fresh visitors get separate fictional runs and the background follow-up arrives without a meeting client connected.
- [x] In the workspace demo, ask a question by voice before and after a dependency change. Verified automatic turn submission, updated answers and source links, streamed playback, and the closed-tab follow-up with live OpenAI and injected browser mic frames.
- [x] Check the public demo's paid voice limit across concurrent runs and restart. The keyless dependency workflow remains available independently of the budget.
- [ ] Verify Ask Sabha AI and the meeting voice flow over public HTTPS with a physical microphone and live Sarvam. Two live OpenAI fixture turns took 6.51 s and 5.12 s to browser playback, above the 3 s demo target.
- [ ] Collect at least three unassisted demo runs and time the evidence reveal. Follow the [demo walkthrough](demo-walkthrough.md).
- [x] Give the workspace a floating, keyboard-accessible dock and carry the same visual identity through the dashboard, Ask Sabha AI, and meeting room. Verify desktop and mobile layouts, theme switching, and the blocker-to-ticket workflow.
- [x] Keep the welcome header and dashboard tabs in place across view changes and dock expansion. Center the compact workspace initial, anchor appearance controls at the bottom of the desktop dock, and check the mobile menu overlay and text contrast in both themes.
- [x] Run live Sarvam tool calls and answer composition for typed and spoken questions. Verify current SQLite records drive answers after a dashboard change, questions about missing records get an uncertainty reply, and an upstream error surfaces separately.
- [x] Store browser-scoped Ask Sabha AI threads with sources and voice replay. Verify a Checkout ownership follow-up in the same thread, reload and reopen the transcript, and confirm **New chat** starts without prior context. Test run and browser isolation at the API.
- [x] Use blue and gold in the workspace. In a fresh Chromium session, verify that opening the demo meeting from the dashboard loads the charcoal palette with violet controls.
- [x] Open the workspace in Light when no appearance preference is saved. Verify saved preferences and changes to system appearance when System is selected.
- [x] Stream complete spoken sentences from Ask Sabha AI while the model continues writing. Verify early audio over the local Sarvam API, reject unfetched citations before synthesis, and stop queued clips on interruption.
- [x] Verify the meeting-room interruption with recorded speech and live Sarvam. Check that playback stops, the next utterance saves the requested blocker, and the current speaker remains up after the acknowledgement and a silence event.
- [x] Verify that a direct outcome check uses the cited workspace status and resolved prerequisites. A model claim about shipment must be replaced before it reaches chat or speech when the model classifies the question as an outcome check.
