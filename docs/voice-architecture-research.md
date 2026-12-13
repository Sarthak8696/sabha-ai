# Sabha AI voice conversations and proactive follow-ups

Research and code review, December 10, 2026. The observations below describe the baseline at the time of review. See the [architecture document](architecture.md) for the implemented blocker worker and progressive playback path.

## What the reference products demonstrate

- **ChatGPT dots initiate conversations.** OpenAI describes dots that research in the background, act on connected context and scheduled work, then reach out with results or a question. A dot can do this while the user's computer is off. The public product docs describe the behavior. The follow-up worker proposed here is Sabha AI's design. [Meet dots](https://learn.chatgpt.com/docs/dots) · [Background activity](https://help.openai.com/en/articles/20001530-getting-started-with-your-dot)
- **A voice session can keep listening while tools run.** OpenAI documents three API architectures: GPT-Live with full-duplex audio and a separate backend, Realtime API for an integrated speech-to-speech session, and a chained speech pipeline. GPT-Live client delegation can use an existing agent and send a verified result back for speech while the session is still open. [Voice architectures](https://developers.openai.com/api/docs/guides/voice-agents) · [GPT-Live delegation](https://developers.openai.com/api/docs/guides/live-delegation)
- **Voice and typed chat can use the same context and tools.** Claude documents this behavior in its voice mode, along with interruption by speaking. In a group, deciding when a person has finished and deciding whether they were addressing the assistant are separate problems. A multiparty preprint reports weak zero-shot turn selection across its tested models. [Claude voice mode](https://support.claude.com/en/articles/11101966-use-voice-mode) · [Multiparty turn-taking research](https://arxiv.org/abs/2603.11409)

## What the baseline did

| Symptom | Observed behavior |
| --- | --- |
| Slow replies | The browser waits for Smart Turn or the five-second quiet fallback, uploads a WAV, then waits for transcription, a separate intent-model request, and the agent's tool loop. The browser requests TTS after the room response returns and decodes the entire clip before playing. One previous OpenAI rehearsal spent 5.81 s reaching the saved reply and another 1.81 s fetching its MP3. Endpointing and audible playback were outside that measurement. [Turn detection](../sabha/web_assets/turn-detection.mjs) · [Audio endpoint](../sabha/web.py) · [Audio playback](../sabha/web_assets/reply-playback.mjs) · [Rehearsal](beta-release.md#verified-in-the-repository) |
| Interrupting does nothing | The browser resets capture state when playback starts and discards microphone frames during playback. [Room capture](../sabha/web_assets/room.js) |
| A follow-up is missed or the tool never runs | The room infers continuity from the last two messages. It runs the agent with local skills and delegation. The generic agent supports connectors, and the CLI passes them in. The browser path leaves them out. [Meeting routing](../sabha/meeting.py) · [Agent tools](../sabha/agent.py) · [CLI wiring](../sabha/__main__.py) |
| Useful things go unpicked up | A `listen` decision in a normal or facilitator room saves the transcript only. Transcribe mode has a separate silent note-extraction path. A classifier error in the normal path can roll back the transcript because the remote call is inside the room write transaction. The browser silence timer only drives an active facilitated round. [Meeting handling](../sabha/meeting.py) · [Room storage](../sabha/storage/rooms.py) · [Room timer](../sabha/web_assets/room.js) |

The code review reproduced the silent `listen` path, missing browser Jira tools, and transcript rollback with synthetic inputs and a temporary SQLite database. The existing room and turn-detection suites passed 20 tests. Live Sarvam browser latency and physical interruption remain to be measured.

## Proposed design

```mermaid
flowchart LR
    Mic["Browser microphone"] -->|"Continuous audio"| Voice["Voice session and turn controller"]
    Voice -->|"Streaming audio, can be interrupted"| Speaker["Browser playback"]
    Voice -->|"Final speaker-attributed utterance"| Transcript["Transcript store"]
    Transcript --> Agent["Meeting agent and scoped tool executor"]
    Agent -->|"Reply or tool result"| Voice
    Transcript -->|"Silent extraction"| Memory["Evidence-linked blockers and follow-ups"]
    Memory --> Worker["Server worker: due time or evidence change"]
    Worker --> Chat["Durable chat update"]
    Chat --> Browser["In-app conversation"]
```

**Live conversation.** Keep the echo-cancelled mic running while output plays. Transcribe as people speak, distinguish a thinking pause from completion, and distinguish a quick “yeah” from “wait, actually.” On a deliberate interruption, stop playback locally, discard chunks from the superseded reply, and preserve the part the listener heard in the agent's context. One controller commits each finalized turn. Use explicit conversation state so that a direct chat or a reply to Sabha AI can continue without saying its name again. In a group, ordinary discussion can feed silent extraction. Facilitator mode can open and hand off when it has the floor. Transcribe mode keeps public replies off. [Turn handling](https://docs.livekit.io/agents/logic/turns/) · [Adaptive interruption handling](https://docs.livekit.io/agents/logic/turns/adaptive-interruption-handling/)

**Tools and memory.** Commit the finalized transcript before running remote models. Route chat and voice through the same workspace-scoped executor. Give a lookup its own task so a user can correct it while it runs. Use turn IDs to ignore stale replies and report a result only when the tool verifies it. Start with one approved read tool. Issue creation continues to require a draft with its source excerpt and explicit, retry-safe approval.

**Initiative without a prompt.** Save a follow-up when an opted-in workspace's meeting reveals an unresolved blocker. Start with a workspace-configured review interval. Later, an approved connector can emit status changes. A server worker checks the evidence at the trigger time and may post a short update, ask for the missing decision, or stay quiet. Persist the message with its reason, source excerpt, and event key so retries and restarts yield one visible update. The update belongs to the in-app conversation and can show up after reconnecting. This works with the browser closed. During a live meeting, any spoken follow-up still needs permission to take the floor.

## Proofs of concept in order

1. **Prove initiative with the browser closed.** Record a fictional meeting where someone says, “Checkout is waiting on staging credentials.” Let Sabha AI capture the blocker without being addressed. Close the tab. When the review is due, reopen the conversation and see “Checkout is still marked blocked on staging credentials. Priya, is that still current?” with the transcript excerpt. Use a controllable clock. Replay the trigger and restart the worker. Expect one message while the blocker is open, silence if it is closed before review, and isolation between workspaces. A later test can use a verified dependency change as the trigger.
2. **Prove a real voice-and-tool exchange.** Compare the existing browser path with Pipecat SmallWebRTC, streaming Sarvam Saaras v4 recognition, the existing configurable agent loop, and streamed Bulbul v4 Flash playback. Reuse the room and domain tools. Use Smart Turn as the existing endpointing baseline. Test “Is the checkout ticket blocked?” followed by “Wait, I meant the payments ticket” during output, plus an unaddressed side conversation. Verify the final answer uses the corrected lookup. If available, run GPT-Live over the same tool as a speech-to-speech reference. Sarvam remains the product default. [Pipecat transport](https://docs.pipecat.ai/client/concepts/choosing-a-transport) · [Sarvam Pipecat integration](https://docs.sarvam.ai/api/integration/pipecat-production-guide) · [GPT-Live delegation](https://developers.openai.com/api/docs/guides/live-delegation)
3. **Measure the feel before selecting a provider path.** Use the same 30 or more fictional turns in English, Hindi, and Hinglish, including long updates, one- to three-second thinking pauses, echo, side conversation, and a slow or failed read. Compare end of speech to first audible answer, interruption cutoff, premature handoffs, missed or unsolicited public replies, and accuracy against real tool results. Use the existing beta targets of 1.8 s p50 and 3 s p95 to first audible reply, with tool latency reported separately, 250 ms p95 cutoff on deliberate interruption, and at least 19 of 20 thinking pauses preserved. [Beta gates](beta-release.md#voice-and-conversation-gates) · [Full-Duplex-Bench](https://arxiv.org/abs/2507.23159)
