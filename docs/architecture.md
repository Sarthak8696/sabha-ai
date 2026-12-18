# Sabha AI architecture

Sabha AI is a Python 3.11+ application. The browser room accepts speech and chat. The CLI runs a single turn with optional connector tools. An admin portal and an operator CLI manage workspace configuration in Postgres. The agent and standup skill are reused by the meeting room and agent CLI, which use different stores and rules for when to respond.

The [voice architecture research](voice-architecture-research.md) records the December 10 baseline and remaining streaming proposals. The current blocker worker and playback path are described below. Verification is tracked in the [design checklist](design-checklist.md).

## 1. Components and boundaries

```mermaid
flowchart TB
    subgraph Client["Browser tab"]
        UI["room.js · roster, transcript, controls"]
        Portal["admin.js and admin-meetings.js · workspace overview, recent records, and settings"]
        DashboardUI["admin-dashboard.js · live overview, blockers, notes, and ticket views"]
        DemoVoiceUI["admin-ask.js and demo-voice.js · call screen, transcript panel and speech activity"]
        RealtimeUI["admin-realtime.js and realtime-voice.mjs · the live call: mic, mute and hang up over WebRTC"]
        FreshRun["fresh-run.mjs · starts a new demo run when this run's questions are used up"]
        Brand["brand.css and icons.svg · workspace palette, typography, waveform, and icons"]
        Tour["tour.js and tour-flow.mjs · guided tour with session progress"]
        DemoPalette["demo-theme.css · charcoal and violet meeting palette"]
        Appearance["Theme and sidebar preferences · localStorage"]
        Capture["AudioWorklet · PCM frames"]
        VAD["SpeechTurns · speech onset, pause detection, WAV encoding"]
        Player["reply-playback.mjs · streamed MP3 or Web Audio fallback"]
        Capture --> VAD --> UI
        UI --> Player
        VAD --> DemoVoiceUI --> Player
        DemoVoiceUI --> FreshRun
        Portal --- Appearance
        Portal --> DashboardUI
        UI --- Brand --- Portal
        UI --- Tour --- Portal
        UI -.->|Demo meeting| DemoPalette
    end

    subgraph App["Python process"]
        API["web.py · FastAPI / Uvicorn"]
        Demo["demo.py · isolated seeded workspace and live room"]
        DemoWorkspace["demo_workspace.py · fictional tickets and workspace API"]
        DemoVoice["demo_voice.py · grounded questions and scoped playback"]
        Realtime["realtime_voice.py · optional live voice: handshake, read-only lookups, session caps"]
        VoiceStream["voice_stream.py · sentence synthesis and browser events"]
        DemoAnswers["demo_answers.py · workspace lookup tools and cited model replies"]
        ReportingGraph["organization.py · per-workspace reporting graph in memory"]
        DemoRecords["storage/demo_records.py · workspace tickets, roster, and reporting lines"]
        Meeting["meeting.py · meeting modes, room events, and turn processing"]
        Prompts["prompts.py · Sabha AI's goal and rules, with the tool list generated from the registered tools"]
        Teammates["teammates.py · simulated teammates answer from their own records"]
        DemoTrackers["connectors/demo_trackers.py · Jira and GitLab tools for the demo workspace"]
        TicketBook["storage/tickets.py · retry-safe ticket creation"]
        Budget["demo_budget.py · per-run and daily provider units"]
        Worker["followups.py · extraction and due review worker"]
        Dependencies["dependency_followups.py · workspace graph and resolution publisher"]
        Extract["blocker_extraction.py · semantic findings and source validation"]
        CLI["__main__.py · one CLI turn"]
        Admin["admin.py · workspace HTTP routes"]
        Dashboard["storage/dashboard.py · workspace follow-up state"]
        Jira["Jira adapter · read-only recent issue search"]
        Ops["control_plane.py · operator commands"]
        Agent["agent.py · model and tool loop"]
        Skills["skills · standup, meeting notes, scratchpad"]
        Registry["connectors · factories, allowlists, names"]
        Speech["providers/speech.py · speech HTTP adapters"]
        TurnModel["providers/turn.py · Smart Turn v3.2 on CPU"]
        Chat["providers/chat.py · chat HTTP adapters"]
        API --> Meeting
        API --> VoiceStream --> Speech
        API --> Admin
        Admin --> Dashboard
        Admin --> Jira
        API --> Speech
        API --> TurnModel
        Demo --> DemoVoice
        Demo --> Realtime
        Realtime -->|"Same read-only workspace tools"| DemoAnswers
        Demo --> DemoWorkspace
        Demo --> DemoRecords
        DemoVoice --> TurnModel
        DemoVoice --> Speech
        DemoVoice --> DemoAnswers --> Agent
        DemoAnswers -->|Compose cited reply| Chat
        DemoAnswers --> ReportingGraph
        DemoWorkspace --> DemoRecords
        Meeting --> Chat
        Meeting --> Agent
        Meeting --> Prompts
        Meeting --> Teammates --> Chat
        Meeting --> DemoTrackers --> TicketBook
        Demo --> Budget
        CLI --> Agent
        CLI --> Speech
        CLI --> Registry
        Registry --> Agent
        Agent --> Skills
        Agent --> Chat
    end

    subgraph Data["Persistence"]
        Rooms[("Room repository · SQLite or Postgres")]
        DemoRooms[("Isolated workspace demo database")]
        CLIStore[("CLI state and memory · SQLite")]
        Control[("Memberships, settings, sessions, and connectors · Postgres")]
    end

    UI -->|"HTTP + JSON or audio WAV"| API
    API -->|"Server-Timing phase durations"| UI
    Portal -->|"JSON + HttpOnly session"| API
    DashboardUI -->|"Follow-up data and actions"| API
    VAD <-->|"Pause candidate WAV and completion decision"| API
    API -->|"MP3 chunks or speech error"| Player
    VAD -->|"Speech onset stops playback"| Player
    Meeting --> Rooms
    Meeting -->|"Enqueue finalized turn"| Worker
    Worker <-->|"Pending turns, blockers, and deliveries"| Rooms
    Worker --> Extract --> Chat
    Rooms -->|"Delivered follow-ups"| API
    Dashboard -->|"Workspace blocker graph and resolution markers"| Dependencies
    Worker --> Dependencies
    Dependencies -->|"Evidence-linked deliveries"| Rooms
    Demo -->|"Same room repository and markers"| DemoRooms
    TicketBook -->|"Tickets, requests and source excerpts"| DemoRooms
    Budget -->|"Run unit counts"| DemoRooms
    DashboardUI <-->|"Dashboard, tickets, reporting lines, blocker links and resolution markers"| DemoWorkspace
    DemoWorkspace --> DemoRooms
    DemoRecords --> DemoRooms
    Demo -->|"Run-scoped browser room routes"| API
    Demo -->|"Background tick, dependency publication only"| Dependencies
    DemoVoiceUI <-->|"Saved chats, questions, sources and reply audio"| DemoVoice
    DemoVoice <-->|"Demo state, saved threads, voice usage and replies"| DemoRooms
    DemoVoiceUI -->|"Call screen, when live voice is available"| RealtimeUI
    RealtimeUI <-->|"Offer, answer, and read-only lookups"| Realtime
    RealtimeUI <-.->|"Audio and events over WebRTC"| OpenAIRealtime["OpenAI Realtime · optional"]
    Realtime -.->|"Offer plus a server-built session; key stays on the server"| OpenAIRealtime
    Skills --> Rooms
    Skills --> CLIStore
    CLI --> CLIStore
    CLI --> Control
    Admin --> Control
    Admin -->|"Create and review workspace meeting records"| Rooms
    Dashboard -->|"Source-linked notes, resolution, pinning, and blocker links"| Rooms
    Jira --> JiraCloud["Jira Cloud issue search"]
    Ops --> Control
    Chat --> LLM["Sarvam chat · OpenAI override"]
    Speech --> STT["Saaras transcription · OpenAI override"]
    Speech --> TTS["Sarvam Bulbul, OpenAI speech, or ElevenLabs"]
    Teammates -.->|"Optional teammate voices"| Speech
    Registry --> Ext["Jira Cloud, Brave, or MCP servers"]
    Registry --> DemoTrackers

    classDef execution fill:#dcf3e9,stroke:#256253,color:#12251f
    classDef persistence fill:#e9effc,stroke:#4b61a3,color:#14213e
    class Meeting,Agent,Skills execution
    class Rooms,CLIStore,Control persistence
```

| Component | What it owns |
|---|---|
| [Browser assets](../sabha/web_assets/) | The admin home shows blockers, notes, dependencies, recent Jira tickets, and up to three meeting records. A dashboard source link opens the meeting record and focuses the linked transcript entry. The workspace uses blue with gold primary actions. The demo meeting room adds charcoal surfaces and violet controls through `demo-theme.css`. The workspace and room share typography, the waveform mark, and a same-origin SVG sprite. The admin stores appearance and sidebar preferences in localStorage. Browser assets use ETag revalidation. |
| [FastAPI entry point](../sabha/web.py) | HTTP request validation, temporary audio files, provider configuration, and response streaming. Uvicorn runs the app. |
| [Admin API](../sabha/admin.py) | Issues secure cookies from operator-provisioned access codes, checks owner/admin membership, validates drafts, and edits tenant settings through the control plane. |
| [Meeting workflow](../sabha/meeting.py) | Meeting startup, roster selection, silence events, room events, and committing each room turn. Every facilitated turn runs one model loop with the room's skills. Whether to speak is the model's decision. The reserved reply `[silent]` posts nothing, and the marker is removed if a model adds it after real text. It has no FastAPI dependency. |
| [Blocker follow-ups](../sabha/followups.py) | An opt-in server worker extracts blocker changes from finalized participant turns, reviews open blockers when due, and records in-app follow-ups. Model output needs an exact transcript excerpt and can resolve only known local blocker IDs. |
| [Dependency publication](../sabha/storage/dependency_followups.py) | Observes workspace blocker graph resolution, rechecks all current prerequisites and targets under room locks, and records one evidence-linked update per downstream blocker. |
| [Workspace demo](../sabha/demo.py) | Loads the shared dashboard into an isolated workspace. It mounts the live meeting routes with run-scoped access and runs the dependency publisher. New transcript-backed blockers can enter the graph and the Q&A alongside seeded records. |
| [Workspace answers](../sabha/demo_answers.py) | Runs read-only workspace tools through the shared agent loop, then uses the configured model to compose a cited reply from current records. |
| [Demo chats](../sabha/storage/demo_chats.py) | Stores browser-scoped threads, ordered questions, citations, and links to stored replies in the demo database. |
| [Agent runtime](../sabha/agent.py) | The model contract, tool schemas, dispatch, result feedback, shared tool budget, and optional delegation. |
| [Skills](../sabha/skills/) | Python classes that expose tools. Standup owns turn order. Meeting notes and the scratchpad own different kinds of saved context. Floor lets Sabha AI invite a simulated teammate to answer a direct question. |
| [Prompts](../sabha/prompts.py) | Sabha AI's goal, voice, rules for when to speak, and facilitation rules. The tool list in the system prompt is generated from the tools registered for the turn, so the prompt cannot describe a tool that is not there. A facts section reports the meeting mode, who is present, and the standup state. |
| [Teammates](../sabha/teammates.py) | Each simulated teammate speaks in its own model call from a persona prompt and only its own tickets and blockers. A teammate cannot call tools. |
| [Demo trackers](../sabha/connectors/demo_trackers.py) | Jira and GitLab tools for the demo workspace: `search`, `issue`, and `create_issue`. They write through [the ticket book](../sabha/storage/tickets.py), which makes creation retry-safe and capped per run. Switching a connector off in the workspace removes its tools from the next turn. |
| [Run budget](../sabha/demo_budget.py) | Counts model and speech work per run in units and stops a run that passes its limit while leaving the dashboard available. The deployment-wide daily limit still applies. |
| [Providers](../sabha/providers/) | Chat and audio HTTP calls. Chat adapters share a Chat Completions request format. The application holds provider keys server-side. |
| [Connectors](../sabha/connectors/) | Build and register external tools for the CLI. Each connector can be enabled independently. |
| [Storage](../sabha/storage/) | SQLite and Postgres repositories. The two room backends share the same repository interface. |

`pyproject.toml` keeps FastAPI, Uvicorn, and Smart Turn dependencies in the `web` extra, Psycopg in `postgres`, and the MCP SDK in `mcp`. The base CLI uses Python's standard library for HTTP and SQLite. Its optional macOS audio mode uses FFmpeg for recording and either `ffplay` or `afplay` for playback.

## 2. From a spoken turn to the next reply

| Room mode | What starts it | Who has the floor |
|---|---|---|
| Facilitator | A successful **Join with mic** or **Start meeting** submits the selected present participant IDs. The server starts the standup, then shows the model a `meeting_started` room event so Sabha AI writes the opening in her own words. | Sabha AI hands off using the roster. If a participant stays quiet, a `quiet_timeout` event lets her call the next pending person. It continues until all present participants have given an update or someone ends the round. A direct request in the middle of the round is answered without ending it. |
| Transcribe | The same start action saves the room mode, without creating a standup or opening reply. | A human leads. Sabha AI stores finalized utterances and can save clear blockers, decisions, and actions through the note tool. It suppresses public replies and playback. |

The demo room holds four simulated teammates, Maya, Priya, Lee and Aarav, and the visitor, who joins by name. Outside the demo the roster contains two selectable roles. Attendance is set manually before kickoff. The backend uses those IDs for validation and turn order. There is no participant discovery, shared-mic attribution, or synchronized multi-user room yet. The selected mode is fixed after start. Use a new room for a different mode. Rooms created before mode selection can still use the reactive, spoken or typed standup command.

The browser's **Leave** action stops the local microphone, playback, and quiet timer, and discards audio turns that have yet to be sent. The transcript stays in the room. An in-flight request can still complete. Reopen the room from its address to read the same transcript and follow-ups.

```mermaid
sequenceDiagram
    participant B as Browser
    participant W as FastAPI
    participant T as Smart Turn
    participant S as Speech providers
    participant M as Meeting workflow
    participant A as Agent
    participant L as Chat model
    participant D as Room database

    alt Microphone turn
        B->>B: Collect local PCM frames until a short pause
        B->>W: POST up to eight seconds of recent audio for turn detection
        W->>T: Score completion on the room server
        T-->>W: Completion probability
        W-->>B: Completed or keep listening
        B->>B: Submit on confident completion or five seconds of quiet
        B->>W: POST audio with room, participant, and event IDs
        W->>W: Validate request and write temporary audio
        W->>S: Saaras transcribes the completed audio by default
        S-->>W: Final transcript text
    else Typed turn
        B->>W: POST message with participant ID, event ID, and text
    end
    W->>M: Process finalized text and load room mode
    M->>D: Lock room, resolve speaker, check event ID
    alt Event already recorded
        D-->>M: Existing snapshot
    else New event
        M->>D: Stage transcript entry
        opt Proactive follow-ups enabled
            M->>D: Enqueue extraction and commit transcript before the reply model
        end
        alt Transcribe mode
            M->>A: Extract important notes with the note tool
            A->>D: Save clear decisions, blockers, or actions
        else Facilitator or reactive room
            M->>L: Route the turn and extract the expected speaker's update when eligible
            L-->>M: Intent and optional update with blocker excerpt
            alt Routine facilitator update with a structured result
                M->>D: Save update and deterministic handoff through Standup
            else Addressed request or other supported standup action
                M->>A: Pass utterance, history, state, and allowed tools
                loop Until ready to speak, final text, or tool budget exhausted
                    A->>L: Send messages and available tools
                    alt Tool calls
                        L-->>A: Tool names and arguments
                        A->>D: Read or change state through selected skills
                    else Final answer
                        L-->>A: Text with no tool calls
                    end
                end
                opt Addressed spoken reply with read-only tool work
                    A->>L: Stream final sentences after tools finish
                    L-->>A: Completed sentences
                    A-->>W: Queue sentences for synthesis during generation
                    W->>S: Synthesize each sentence as it arrives
                    S-->>W: Return playable clips
                    W-->>B: Send clips as they become available
                end
                A-->>M: Final reply
                M->>D: Stage assistant message when there is a reply
                Note over M,D: A saved note from the current speaker keeps their update open
            end
            A-->>M: Final reply
            M->>D: Stage assistant message unless the reply is silent
        end
        M->>D: Commit the turn and its skill effects
    end
    W-->>B: Committed room snapshot
    opt Replay or single saved reply
        B->>W: GET speech for the saved assistant message
        W->>S: Open a Sarvam Bulbul audio stream
        S-->>W: Audio chunks
        W-->>B: Send MP3 or an actionable speech error
        B->>B: Start playback from buffered MP3 chunks where supported
        opt Participant begins speaking
            B->>B: Stop playback and abort the old speech request
        end
    end
```

### Capture and playback

1. **Join with mic.** The browser requests permission with `getUserMedia`, enables echo cancellation and noise suppression, and sends one channel into the audio worklet. The worklet emits 40 ms PCM frames. The page stays in listening mode between turns.
2. **Detect the end of the turn.** `SpeechTurns` uses frame amplitude to find the start of speech and keeps up to eight lead-in frames. After 800 ms of quiet, it sends up to the last eight seconds of the utterance, including a 160 ms audio tail, to the room server. Smart Turn v3.2 analyzes that audio with a Whisper feature extractor and ONNX Runtime. A score of at least 0.7 ends the turn. Resuming speech invalidates the pending decision. The browser submits after five seconds of quiet if the model is uncertain or unavailable. The candidate endpoint does not persist audio or forward it to a provider. The model weights are cached on first use. The full turn has no fixed duration cutoff.
3. **Identify the source and upload.** The browser captures the participant selected in **Speaking as** when speech begins. It encodes the completed audio as mono 16 kHz WAV and sends one request per turn. Uploads from the tab are handled in order, with up to six waiting turns. In this demo the selected role supplies the name. There is no voice identification or separate stream per person.
4. **Transcribe.** FastAPI validates the media type and streams the upload to a temporary file. By default Sarvam Saaras v4 transcribes the spoken language. The adapter splits WAVs into chunks of up to 30 seconds for Sarvam's REST limit and joins the results as one turn. The 4 MiB upload limit still applies to other audio formats. Only final text is added to the transcript. Streaming recognition and partial captions are planned.
5. **Play the reply.** A join, start, or send gesture unlocks audio. A conversational voice turn can start playback from the first completed sentence. The browser plays the clips in order with Web Audio. Standup prompts, confirmations of saved notes, and replay use the saved-message speech endpoint. The mic continues to process echo-cancelled input during playback. Two consecutive voiced frames trigger local cancellation during playback, discard queued clips, and leave the mic recording the interruption. The browser drops the rest of the audio stream once it has the committed room snapshot. **Play last reply** retries a saved response.

### Provider selection

| Stage | Default today | How it is configured |
|---|---|---|
| Browser turn detection | Smart Turn v3.2 on the room server, with a local silence fallback | `SABHA_SMART_TURN_MODEL` selects a local ONNX file. Otherwise the server caches the pinned model checkpoint from Hugging Face. |
| Speech-to-text | Sarvam `saaras:v4` with language detection | `SARVAM_STT_MODEL` and `SARVAM_STT_LANGUAGE` override the defaults. Use `SABHA_STT_PROVIDER=openai` in the browser or `--stt openai` in the CLI for `gpt-4o-mini-transcribe`. That model is given a short hint naming Sabha AI and repeats it for a silent or noisy clip, so the adapter removes the hint from the result and the room rejects an empty transcript as no speech. |
| Agent loop | Sarvam `sarvam-105b-conversations` | `SABHA_AGENT_PROVIDER=openai` selects OpenAI in the browser. `OPENAI_MODEL` and `SARVAM_MODEL` select the model. The CLI uses `--agent-provider` and `--agent-model`. |
| Text-to-speech | Sarvam `bulbul:v4-flash`, Zarina's feminine `zarina_en_conversation` persona, Indian English, pace `1.0`, temperature `0.6` | `SARVAM_API_KEY`, optional `SARVAM_SPEAKER`, `SARVAM_LANGUAGE`, `SARVAM_TTS_PACE` (0.5–2), and `SARVAM_TTS_TEMPERATURE` (0.01–1). The CLI and browser use the same env configuration. Use `SABHA_TTS_PROVIDER=openai` for OpenAI `gpt-4o-mini-tts` or `elevenlabs` for ElevenLabs. ElevenLabs takes `ELEVENLABS_API_KEY`, an optional `ELEVENLABS_VOICE_ID` (a premade voice by default), an optional `ELEVENLABS_MODEL` (Flash v2.5 by default), and an optional `ELEVENLABS_TEAMMATE_VOICE_IDS` such as `maya=VOICE_ID,priya=VOICE_ID`. A teammate with no mapped voice stays text only. |

**Where latency comes from.** The browser waits for a short pause and a Smart Turn decision, then uploads and transcribes. The expected facilitator speaker's routine update can be routed and extracted in one structured chat request. The application checks any blocker excerpt against the utterance, applies the existing Standup skill, and writes the handoff immediately. Addressed requests still run through the tool loop. The room agent may request a structured spoken reply once that work is complete. Synthesis overlaps model generation for read-only requests. Confirmations for changes to the room use audio after commit. Ambient blocker extraction runs separately when enabled.

Voice rehearsal measures successful transcription, tools and reply, and total meeting processing through the audio response's `Server-Timing` header. The speech response reports time until upstream TTS headers. With the `voiceTiming=1` query parameter, the browser logs the last voiced frame to playback start, intermediate intervals, and turn outcome. The start event is a browser measurement. Physical output and echo still need testing on speakers and headphones. The trace contains event IDs and timing metadata and stays in the browser console.

**The facilitator's silence timer is separate from speech detection.** After kickoff, the browser waits five seconds while the mic is enabled and nobody is speaking. It also waits for pending turns and assistant playback to finish. Speech onset cancels the timer. The browser sends the latest transcript position with its silence event so the server can reject a stale or duplicate event. The standup skill normally defers the current speaker and calls on the next pending participant. When an addressed request saves a note for the current speaker, the same transaction marks their update as still due and returns a short confirmation. Browser and server both hold the floor through silence. A completed update or an ended standup releases the hold. The hold is stored in the existing standup state.

### Proactive blocker follow-ups

```mermaid
sequenceDiagram
    participant B as Browser room
    participant A as FastAPI and meeting workflow
    participant D as Room database
    participant W as Follow-up worker
    participant M as Configured chat model
    B->>A: Final typed or spoken turn
    A->>D: Commit transcript and extraction job together
    W->>D: Load next unfinished turn and open blockers from that room
    W->>M: Extract and verify new or explicitly resolved blockers
    M-->>W: Verified findings with source excerpts
    W->>D: Save notes, blocker state, and due time
    Note over W,D: Worker ticks with no browser connected
    W->>D: Recheck due blocker and workspace resolution marker
    W->>D: Persist one follow-up with its source or suppress a resolved blocker
    B->>A: Reopen room or poll follow-ups while visible
    A->>D: Read authorized room follow-ups and notes
    A-->>B: Follow-up message and transcript link
```

Set `SABHA_BLOCKER_FOLLOWUP_SECONDS` to a positive review interval to enable the worker for the deployment. Zero or an unset value disables capture of new follow-ups and processing of queued ones. Existing deliveries remain readable. FastAPI starts the worker during its lifespan. It reads and writes `followup_turns` and `blocker_followups` in the room database. The due time starts at transcript capture. Source-only model reads run outside room write transactions, with bounded retries and earlier turns processed first in each room. The worker checks pending turns before delivery, so explicit resolutions captured during an outage can suppress it. Concurrent workers can repeat an extraction read. Short locked commits and stable room, event, and note keys ensure one stored delivery.

Extraction uses the six preceding participant turns and the room's recorded open blockers as context. Proposed openings and closures require a verbatim excerpt from the latest turn. When there are candidates, a separate model pass checks that they describe current obstacles or completed resolutions. This stays off the immediate voice response path.

New blockers appear as normal meeting notes and on the workspace dashboard. The worker consults the dashboard's resolved marker at delivery, and an explicit transcript resolution updates that marker in workspace rooms. Follow-ups are in-app text linked to the source utterance. They remain separate from the live transcript and never take the floor in Transcribe mode. Workspace room reads use the existing admin-session membership check. Demo rooms use their existing unlisted room URLs. The worker catches up when the server restarts with the same room database and follow-ups enabled.

### Dependency-change follow-ups

The worker also checks workspace graph changes. It considers open downstream blockers linked to one or more upstream blockers with transcript sources in the same workspace. When all current upstream resolution markers are set, it stores one update keyed by workspace and downstream blocker. It keeps the downstream blocker open and asks the speaker to confirm whether work can resume. The message retains the original excerpt, evidence for each prerequisite, and the timestamp of each resolution. A prerequisite reopened before the worker commits keeps it quiet. Publication uses the persisted graph and markers and requires no model call.

```mermaid
sequenceDiagram
    participant U as Workspace admin or demo visitor
    participant B as Dashboard repository
    participant D as Room database
    participant W as Dependency publisher
    participant R as Follow-ups panel
    U->>B: Link an open meeting blocker to its prerequisite
    B->>D: Validate the workspace and reject dependency cycles
    U->>B: Mark upstream blocker resolved
    B->>D: Commit a workspace-scoped marker
    Note over W,D: Background tick with meeting tab closed
    W->>D: Read and lock target and prerequisite rooms
    W->>D: Recheck active edges, upstream markers and downstream status
    W->>D: Insert one message with both sources
    R->>D: Read original room follow-ups
    D-->>R: Follow-up and links to meeting and prerequisite sources
```

The standalone `sabha.demo:app` creates an independent SQLite workspace per run in a separate demo database. The shared admin dashboard opens with seeded meeting records, blockers, pinned notes, and fictional tickets. **Open demo room** enters the normal meeting interface using the run ID to scope every room read and write. Each visit begins a new standup: the page opens the current run's room while nothing has happened in it, and once a meeting has started or anyone has spoken it starts a new run (`POST /api/demos`, which returns the new run's `room_id`), remembers it as the browser's run, and opens that room, so the dashboard that follows is the new run's. Reloading a room page resumes it, and opening the link in a new tab goes to the current run's room. In Transcribe mode the normal note tool can save a newly reported blocker. The dashboard can link two open blockers from the run and refuses direct resolution while their prerequisites are pending. A reopened upstream marker takes precedence in the current readiness projection. The dashboard reloads both the graph and the ticket view after a write. The publisher uses the same persisted graph and markers. Meeting records show each prerequisite resolution time and its transcript link. The private product admin and its Postgres control plane remain part of `sabha.web:app`. [Workspace demo](demo-walkthrough.md)

### Speaking to the workspace demo

**Ask Sabha AI** opens a dedicated conversation view from the dashboard. The transcript scrolls independently of the bottom composer. **Recent chats** opens previous threads, and **New chat** starts with empty context. The browser signals detected microphone speech and actual reply playback separately, and stops capture when leaving the view. When provider setup is incomplete, the composer accepts drafts and the controls focus the server's setup message. Ticket and roster sources open in a separate tab. Meeting sources open the attributed transcript.

```mermaid
sequenceDiagram
    participant B as Demo browser
    participant V as Demo chat and voice API
    participant S as Speech provider
    participant D as Isolated demo database
    participant A as Agent with workspace lookup tools
    participant M as Configured chat model
    B->>V: List, create, or reopen a chat using the browser cookie
    V->>D: Scope history to the current demo run and browser
    D-->>B: Saved chats or messages via the API
    opt Spoken question
        B->>V: Send pause probe and finalized WAV
        V->>S: Transcribe recorded question
        S-->>V: Question text
    end
    V->>A: Send typed or transcribed question and recent turns in this chat
    loop Until the model returns no calls or the budget ends
        A->>M: Send question, tool definitions and previous results
        M-->>A: Workspace lookup calls or end of tool loop
        opt Model calls a tool
            A->>D: Search or read current run records
            D-->>A: Matching records
        end
    end
    A->>D: Refresh the records fetched by tools
    alt Spoken browser reply
        A->>M: Stream source IDs followed by individual sentences
        M-->>A: Reply kind and source IDs
        A->>A: Validate citations against fetched records
        alt Direct question about an unconfirmed outcome
            A->>A: Build wording from cited status and prerequisites
            A-->>V: Publish grounded outcome
        else Other spoken answer
            Note over M,S: Sentence synthesis overlaps model generation
            loop Each completed sentence
                M-->>A: Next sentence
                A-->>V: Publish sentence as the model continues
                V-->>B: Display sentence text
                V->>S: Synthesize sentence
                S-->>V: MP3 clip
                V-->>B: Queue and play clip
            end
        end
    else Typed reply or legacy API client
        A->>M: Compose a complete cited reply
        M-->>A: Reply kind, text, and source IDs
        opt Direct question about an unconfirmed outcome
            A->>A: Build wording from cited status and prerequisites
        end
    end
    V->>D: Save the reply and chat turn together
    V-->>B: Transcript, answer, sources and speech URL
    opt Replay saved reply
        B->>V: Request this reply's audio
        V->>S: Synthesize the saved reply
        S-->>B: Stream MP3 via the voice API
    end
```

`SABHA_DEMO_VOICE=1` and configured server credentials enable typed and spoken questions. Sarvam is the default for the chat model, transcription, and speech. The browser reuses Smart Turn and interruptible playback from the room. Both input modes run the shared `Agent` with a six-tool-call budget and two read-only local tools, `search_workspace` and `read_workspace_records`. Each tool reads the current run's SQLite data, including the same ticket status projection that the dashboard uses. After the loop, a separate model request writes the reply from refreshed tool results. The server accepts citations only to fetched records. A dashboard resolution changes recorded readiness, while external outcomes require independent evidence. Invalid structured output returns an uncertainty reply. Provider HTTP failures surface separately as retryable errors. [Tool loop](../sabha/agent.py) · [Workspace tools](../sabha/demo_answers.py) · [Public deployment](demo-deployment.md)

The microphone in Ask Sabha AI requests an NDJSON response. After the tools finish, the model streams the reply kind, source IDs, and up to three complete sentences. The server validates citations against fetched records before synthesis. Direct questions that the model classifies as outcome checks use application-generated wording for the cited work item. This wording comes from the current recorded status and cited resolved prerequisites, and preserves uncertainty about external completion. Other replies can start synthesis while the model writes the rest. The browser queues each MP3 clip through Web Audio and stops the queue when the user starts talking. The final event restores the full reply with links and replay. The API also supports a complete JSON response for existing voice clients. [Workspace answers](../sabha/demo_answers.py) · [Voice API](../sabha/demo_voice.py) · [Playback](../sabha/web_assets/reply-playback.mjs)

### Live voice

Ask Sabha AI opens on a call screen: an orb that shows whether Sabha is listening, thinking or speaking, a mic button that starts the call and then mutes and unmutes it, and a hang-up button. The chat is a transcript panel that slides in from the right when you open **Transcript**. It holds the written exchange, saved chats and a box for typing a question. Leaving Ask hangs up.

Live voice is on whenever `OPENAI_API_KEY` is set. `SABHA_DEMO_REALTIME=0` turns it off. When it is off or unavailable, the same screen drives the Sarvam microphone described above, so a deployment with only a Sarvam key behaves as before. The browser talks to OpenAI's speech-to-speech model directly over WebRTC, so there is no separate transcription or speech step.

1. **Handshake.** The browser opens the microphone, creates a WebRTC offer, and posts it to `POST /api/demos/{id}/realtime`. The server rejects anything that is not an audio offer, then forwards it to OpenAI together with a session it builds itself: the model, the voice, the Ask instructions plus a spoken-style addendum, and two read-only tools. The API key never reaches the browser, and the HTTP endpoint accepts no model, voice, instructions or tools from the caller.
2. **Conversation.** Audio and events flow between the browser and the model. Turn detection and interruption are the model's own: the session uses the provider's server-side voice detection, set to need louder speech than its default (`SABHA_REALTIME_VAD_THRESHOLD`, default 0.7) so a small background noise does not cut Sabha off, and a pause of 0.7 s ends a turn. The page reads the events to drive the orb and to build the transcript.
3. **Lookups.** When the model needs a workspace fact it asks for `search_workspace` or `read_workspace_records`. The browser posts the call to `POST /api/demos/{id}/realtime/tools/{name}`. The server checks the arguments, runs the same tool code the Sarvam path uses against that run's records, and returns the result with the records it matched. The browser hands the result back. A session may make 12 lookups. If the user interrupts during a lookup, the result is filed but the model is not told to continue.
4. **Limits.** A run may start any number of sessions unless `SABHA_REALTIME_SESSIONS_PER_RUN` caps it. Each lasts at most `SABHA_REALTIME_SESSION_SECONDS` (default 120): the page ends it on a timer, and the server asks OpenAI to hang up 15 seconds later as a backstop. Each session debits one unit from `SABHA_DEMO_VOICE_DAILY_LIMIT` for every 12 seconds it may last, which is 10 for Ask, and without that variable the day still allows 300 units, or 30 Ask sessions. A start that fails gives the run its session back, but the day's units stay spent.

What differs from the Sarvam path:

- **No check before the words are spoken.** The model speaks as it generates, so the server's validation of citations against fetched records does not apply. The instructions tell it to state only what a lookup returned. That is an instruction, not a check.
- **A visitor can change the instructions.** The browser owns the data channel to the model, so someone with developer tools can send a `session.update` and change what the demo bot says. The server cannot lock a session, and the session time limit bounds the cost. Treat live voice as a demo of the capability, not a guarded surface. Closing that gap would take a server-side connection to the call that monitors and re-applies the session.
- **"Retrieved sources", not "Sources".** The page lists the records the lookups returned. They show what the model had in front of it, not proof that it used them.
- **Not saved.** Live turns appear in the transcript panel but not in the saved chat history, because the server never sees them.
- **Cost.** Audio is billed per token and is far more expensive than the Sarvam chain. Set a spend cap on the OpenAI project; the per-run and daily limits bound the damage but do not replace it. Live sessions share the daily units with the Sarvam chain.
- **Model.** The default is `gpt-realtime-2.1`. OpenAI's model page lists `gpt-realtime-2` as deprecated with a June 1, 2027 shutdown. `SABHA_REALTIME_MODEL` overrides it. Indian-language support is not confirmed for either.

Verified: the handshake, the lookups, the limits and the page logic, with a fake provider and a fake peer connection (pytest, node tests, and the real server and page in a browser), and one real session against OpenAI run by hand. The session field shapes, the event names and the hang-up call (`POST /v1/realtime/calls/{call_id}/hangup`) match OpenAI's API reference. The hang-up is best effort: the timers live in memory, so a restart drops them, and a call the browser already ended may log a rejected hang-up.

#### Live voice in the meeting room

In a demo run's meeting room the same call makes Sabha AI the facilitator. The page becomes a call as well: the stage with its tiles and a live caption, a mic that joins and then mutes and unmutes, and **Leave** to hang up. The meeting panel (transcript, notes, actions, people and a box for typing) slides in from the **Chat** button. The room uses the call whenever live voice is available and the meeting is in Facilitator mode. Transcribe mode keeps the chain microphone, because Sabha AI stays silent there. **Start in chat** remains as a typed route, and without live voice the room is the one described earlier.

The model on the call runs the standup by calling the room's own tools: `standup_update`, `standup_end`, `save_meeting_note`, the scratchpad, `give_floor`, and the Jira and GitLab tools while those connectors are on. The server builds the session itself, from the facilitator prompt with the room's facts and a spoken-style addendum, and `POST /api/demos/{id}/room-live/tools/{name}` runs each call against the room's real state. No server-side model reads the conversation, so these rules keep the room's checks in place:

- **The record decides who is speaking.** A tool call is credited to the latest participant line in the transcript, and the page saves every line before a tool call is let through: what the visitor says (from the call's own transcription), what they type, what Sabha says, and what each teammate says. `standup_update` therefore still needs the right person's turn and a blocker that quotes what they said, and nothing a teammate says can make Sabha create a ticket.
- **Teammates are simulated and speak through the page, not the call.** The server writes each teammate's line (`POST /room-live/teammates/{id}/line`) without a reaction from its own facilitator. The page shows the line as a caption and in the transcript, then tells the model on the call what was said (`Priya: …`), and the model reacts and decides who is next. While voice is on, each demo teammate has their own OpenAI voice (Maya `coral`, Priya `shimmer`, Lee `verse`, Aarav `echo`, none of them Sabha AI's), or an ElevenLabs voice when ElevenLabs speaks for Sabha AI. The page plays the line with the microphone held so the call does not hear it. A teammate with no voice stays a caption, and a line nobody hears is given reading time first, about 0.8 s plus 0.26 s a word and never more than 6 s.
- **Turns wait for the call to be idle.** A teammate is asked for a line only when the model is not speaking, answering or about to answer, and a voiced teammate's audio waits again, up to 15 s, for Sabha's own audio to stop playing. Her audio can outlast the reply that made it, so the call counts her as speaking until the provider reports that the audio has stopped. From the moment the model is told something it counts as busy until it starts to answer, or for three seconds.
- **The quiet round.** After 12 seconds of silence the page asks the server to move the round on. The server does what the text room does and returns an event for the model to say.
- **Open and resume.** The first tap opens the standup on the server with no model call and tells the model to welcome the group. Tapping again after Leave, or after a dropped call or the time limit, tells it where the standup was. Nothing moves on while nobody is on the call, unless the visitor chose the typed route.
- **Typing.** A message typed during the call is saved as the person's, then said to the model.

Limits. A room session lasts `SABHA_REALTIME_ROOM_SECONDS` (default 300) and costs 25 units. If `SABHA_REALTIME_SESSIONS_PER_RUN` is set, it shares that cap with Ask. A session may save 150 lines and make 60 tool calls, and each teammate line costs one unit of the run's own limit and one of the day's, plus one more of each when it is spoken.

What differs from the text room:

- **No check on what is said.** As with Ask, the model speaks as it generates. The tools enforce the standup and ticket rules, but nothing checks the wording of what Sabha says aloud.
- **She can speak when she should stay silent.** The instructions tell the model to say nothing while people talk to each other and to hand the floor over with `give_floor`. That is an instruction, so she may occasionally say something short instead.
- **Speakers and echo.** The call relies on the browser's echo cancellation. A visitor on speakers may be heard twice; headphones avoid it.
- **Teammates need the agent provider.** Their lines come from the server's own model, so a deployment without it can still have the call but no teammates.
- **Saved.** Unlike Ask, what is said in the room is saved in the room's record, as it is in the text room.
- **Same open data channel.** The browser could send a `session.update` here as well, so treat it as a demo and keep the spend cap in place.

Verified: the server (pytest, with a fake provider), the page's ordering and recovery logic (node tests), and the real server and page in a browser with a scripted fake call: joining, the opening, teammate turns, a human's spoken line saved before the tool call that depends on it, a real ticket created and its card shown, mute, Leave, rejoining mid-standup, the quiet round, a dropped connection, the guided tour, the Chat slide-over at desktop and phone widths, and the unchanged room when live voice is off. A real OpenAI call in the room was also tried by hand, and the microphone and call worked. Not measured: reply latency, or how often the model speaks when it should stay silent. Not verified: teammates played with their voices during a call. Their audio was fetched from the speech route for one teammate and from OpenAI for all four voices, but not heard in a live call, so overlap with the microphone and the added delay are untested.

The browser's HttpOnly cookie scopes threads and their playback to one browser within a demo run. `demo_chats` stores thread metadata and `demo_chat_turns` links to the saved reply, question, citations, and topic IDs. The next question gets up to six turns from that thread and its most recent cited topics. Earlier messages provide conversational context. Workspace facts come from current tools. The demo discards temporary audio after transcription. `Server-Timing` reports Smart Turn, transcription, workspace agent, and time to speech headers separately. Each provider call uses the deployment's configured daily budget, including extra model rounds and answer composition. Live room requests share that deployment budget.

The Railway deployment runs `sabha.demo:app` as one container behind a public HTTPS endpoint. Its persistent `/data` volume holds the SQLite runs, follow-ups, saved chats, and usage counters. The service reads its Sarvam credential at runtime, and the browser calls same-origin demo endpoints. [Deployment instructions](demo-deployment.md)

```mermaid
flowchart LR
    Visitor[Visitor microphone and browser] -->|HTTPS demo requests| Demo[Railway container · sabha.demo]
    Demo -->|Scoped runs, follow-ups, saved chats, usage| Volume[SQLite on /data]
    Secret[Sealed Railway service variable] --> Demo
    Demo <-->|Transcription, tool calls, reply composition, speech| Sarvam[Sarvam API]
```

### Teammates, actions, and the run budget in the demo

```mermaid
sequenceDiagram
    participant B as Browser room
    participant W as FastAPI
    participant M as Meeting workflow
    participant T as Teammate model call
    participant A as Sabha AI agent loop
    participant J as Jira or GitLab demo tool
    participant D as Room and workspace database
    B->>W: Join by name, then start the meeting
    W->>M: meeting_started room event
    M->>A: Run the loop with the room's tools
    A-->>B: Opening, with the floor now held by the first teammate
    B->>W: POST teammate turn after a short pause and any speech
    W->>M: Check the teammate holds the floor
    M->>D: Read the persona's own tickets and blockers
    M->>T: Persona prompt, no tools
    T-->>M: The teammate's line
    M->>D: Record the line as source teammate
    M->>A: React to the line
    B->>W: Visitor asks Sabha AI to create a ticket
    W->>M: Reserve run and daily units, then process the turn
    M->>A: Run the loop with the Jira and GitLab tools
    A->>J: create_issue with project, title, owner and the request's event ID
    J->>D: Insert once per request ID and record an action
    J-->>A: Key, project, owner, status and link
    A-->>B: Reply and action card from the stored action
```

**Simulated teammates** are four people from the workspace roster. Each holds a persona prompt built from only its own tickets and blockers. A teammate speaks when it holds the floor: during a standup when it is next in the round, or when Sabha AI invites it with `give_floor` after someone asks it a question. The browser asks for the turn, and the server checks again under the room lock, so two tabs cannot make one teammate speak twice. A teammate's line cannot make Sabha AI create a ticket, and a person cannot post as a teammate.

**Actions are real tool calls.** Jira and GitLab are registered per workspace and can be switched on and off in Integrations. `create_issue` validates the project and assignee, stores the ticket with a request ID derived from the room event so a retry returns the same ticket, keeps the source excerpt, and is capped per run. The action card in the transcript is drawn from the stored action, and the Tickets view reads the same rows.

**Run budget.** Starting a meeting costs one unit, a teammate turn one, a typed message one, a spoken message two, a quiet-timeout event one, and each playback one. A run stops at `SABHA_DEMO_RUN_UNIT_LIMIT` units (80 by default) and refuses with a message that the dashboard stays available. The same units also count against the deployment-wide daily limit. Both reservations happen in one transaction, so a refusal changes neither count.

### Reporting relationships in the demo

The demo persists its ticket catalog and roster alongside meeting records in SQLite. It initializes each demo run once, including older runs on first access. A ticket's `owner_id` references a person in the same run. The **People** view reads that roster and can explicitly change a person's manager. The update runs in one transaction, rejects cycles, and affects only the current run.

The workspace tools build an in-memory `ReportingGraph` from the latest stored roster. They traverse recorded links for managers, direct reports, management chains, or colleagues with the same manager. The model answers from the relationships returned by the tool and cites relevant roster records. The private product's employee directory and automatic reporting-line ingestion remain planned. [Persistence](../sabha/storage/demo_records.py) · [Graph](../sabha/organization.py) · [Workspace tools](../sabha/demo_answers.py)

## 3. The agent, its tools, and standup state

**The prompt explains the job and lists the tools.** [`prompts.py`](../sabha/prompts.py) describes Sabha AI as a scrum master and meeting assistant: she runs standups, asks each present person for an update, keeps notes, and acts when someone asks. Her sections cover how she speaks, when to speak or stay silent, the standup rules, and how to act with tools. The sections that mention `give_floor` or `standup_update` appear only when those tools are registered. A "Tools available right now" list is generated from the registered tools, and a facts section reports the mode, who is present, and the standup state. Both **Sabha** and **Sabha AI** are accepted when someone addresses her. The model decides from the conversation whether a line is meant for her. There is no separate classifier and no trigger-phrase matching.

**Room events.** Starting a meeting and a quiet participant are not utterances, so the server describes them to the model as events: `meeting_started`, and `quiet_timeout` with who did not answer and who is next. The model writes the opening and the handoff. The server still applies the state change itself, so a failed model call rolls the whole step back.

**Agent loop.** The agent receives the actual turn with the roster, standup state, and up to 16 preceding transcript entries. It exposes named tools and JSON argument schemas to the model. For each tool call, Python parses the arguments, resolves the registered callable, and sends back a result tied to the original tool call ID. Expected argument or adapter errors return an error result so the model can respond or recover. The loop completes on a model reply with no tool calls. A tool that fails on an argument the model got wrong, such as a null where text was expected, returns an error result the model can recover from. It aborts if the shared budget of 24 tool calls is exceeded. The model decides the wording of the final response, and a reply of `[silent]` records nothing. Tracker tools run inside the room's write transaction and reuse its connection.

**Delegation.** The shared agent exposes a `delegate` tool that runs the same model in a separate research conversation with only tools marked `delegatable`. With a prompt builder and nothing delegatable, the tool is not offered. Delegation shares the parent tool budget. Browser room tools and the demo tracker tools are not delegatable. In the CLI, enabled Brave and Jira tools can be delegated. MCP tools are not delegated by default.

```mermaid
stateDiagram-v2
    [*] --> Idle
    Idle --> Active: start_standup initializes roster
    Active --> Active: current speaker submits update
    Active --> Active: start again returns current speaker
    Active --> Active: silence advances to another pending speaker
    Active --> Waiting: each pending speaker has been prompted
    Waiting --> Active: someone outstanding gives an update
    Waiting --> Complete: final outstanding speaker gives an update
    Active --> Complete: last participant submits update
    Active --> Complete: end_standup closes early
    Waiting --> Complete: end_standup closes early
    Complete --> Active: start_standup opens a new round
```

The standup tool stores `active`, an ordered `remaining` list, and `updates` with speaker, update, and blocker. Facilitated rooms also use `idle_attempts` and `waiting`. An out-of-turn update returns an error during the named round. After the round pauses for silence, any outstanding speaker can give their update. Successful facilitator updates produce a short named handoff or close, without reading saved updates aloud. A participant can ask for a recap separately. A host can end early, which leaves missing updates visible. The transcript records the conversation across rounds in the same room.

**Public notes and the scratchpad.** `save_meeting_note` writes a visible note or blocker scoped to the room and linked to the event that requested it. `write_scratchpad` creates or replaces an entry by title. `read_scratchpad` gets an exact title or lists the 20 most recently updated titles. Scratchpad contents are available to the agent and excluded from room API responses. The UI does not expose a separate scratchpad editor.

## 4. Storage and HTTP contracts

### Workspace dashboard

The admin dashboard reads saved notes and blockers from workspace-scoped room storage. A browser standup writes new blockers as notes in the same transaction as the update and records the source event. Earlier standup blockers that were stored only in the round link to the meeting record. Resolution and pinning use workspace-scoped dashboard markers and leave the original transcript intact. Dependency edges link two recorded blockers and remain visible while both are open. Workspace membership and write checks run in the admin API before the room repository is accessed.

Recent tickets use a separate request so Jira latency leaves the meeting dashboard responsive. An owner or admin can read up to eight tickets created in the last 14 days from an approved, enabled Jira connector. Connector credentials stay server-side and Jira determines which issues the configured account can see. [Jira Cloud issue search](https://developer.atlassian.com/cloud/jira/platform/rest/v3/api-group-issue-search/)

```mermaid
erDiagram
    ROOMS ||--o{ MESSAGES : contains
    ROOMS ||--o{ SCRATCHPAD : owns
    ROOMS ||--o| MEETING_MODES : configures
    MESSAGES ||--o{ NOTES : requested_by
    MESSAGES ||--o| FOLLOWUP_TURNS : queues
    NOTES ||--o| BLOCKER_FOLLOWUPS : supports
    NOTES ||--o| DEPENDENCY_FOLLOWUPS : supports

    ROOMS {
        text id PK
        text participants "JSON roster"
        text standup_state "JSON current round"
        int next_position
    }
    MESSAGES {
        text room_id PK, FK
        text id PK
        int position
        text participant_id
        text speaker
        text source
        text body
        text created_at
    }
    NOTES {
        text room_id PK, FK
        text id PK
        text event_id FK
        text kind
        text body
        text created_at
    }
    SCRATCHPAD {
        text room_id PK, FK
        text title PK
        text body
        text updated_at
    }
    MEETING_MODES {
        text room_id PK, FK
        text mode
        text present_ids "JSON IDs of present participants"
    }
    FOLLOWUP_TURNS {
        text room_id PK, FK
        text event_id PK, FK
        text due_at
        text available_at
        int attempts
        text finished_at
    }
    BLOCKER_FOLLOWUPS {
        text room_id PK, FK
        text note_id PK, FK
        text evidence
        text due_at
        text resolved_at
        text delivered_at
        text body
    }
    DEPENDENCY_FOLLOWUPS {
        text workspace_id PK
        text blocker_id PK
        text room_id FK
        text note_id FK
        text body
        text evidence
        text dependencies "JSON evidence and resolution times"
        text delivered_at
    }
```

**Room repository.** The default file is `.sabha/rooms.sqlite3`. Setting `SABHA_ROOMS_DSN` uses the same logical tables in Postgres under `sabha_rooms`. The tab keeps its demo room ID and playback preference in `sessionStorage`, and its `demoRoom` URL can open the same room in a fresh tab. A workspace room uses the `room` URL parameter. Creating it from the admin portal writes a workspace meeting record and its room in one transaction. Existing demo rooms are left outside workspace libraries. Transcript messages have a stable ID and monotonically increasing position within a room. The assistant is recorded as source `agent` with no participant ID. Note IDs are derived from the requesting event, note kind, and body to prevent duplicates for an identical call in that event.

| Method and route | Inputs and effects |
|---|---|
| `GET /`, `GET /assets/…` | Serve the room and its static files. |
| `POST /api/rooms` | Create a UUID room with two demo participants and return its snapshot. |
| `GET /api/rooms/{room_id}` | Read the roster, current standup, ordered transcript, public notes, and delivered follow-ups. |
| `GET /api/rooms/{room_id}/followups` | Read delivered follow-ups with transcript event IDs and evidence excerpts, plus the room notes. The open room refreshes this view without triggering delivery. |
| `POST /api/rooms/{room_id}/messages` | Accept JSON with `participant_id`, `event_id`, and `text`. Return the updated snapshot. |
| `POST /api/rooms/{room_id}/audio` | Accept the two IDs in the query and raw audio in the request body. Validate, transcribe, and process the completed turn. |
| `POST /api/rooms/{room_id}/start` | Accept `mode` and `present_ids`. Persist the mode and start the standup only in Facilitator mode. Repeated starts return the existing snapshot. |
| `POST /api/rooms/{room_id}/silence` | Accept `after_position`. Apply the next facilitator action only if the transcript position is current and the standup is active. |
| `GET /api/rooms/{room_id}/messages/{event_id}/speech` | Read a saved assistant message from that room and synthesize it on demand. Participant messages cannot be played through this endpoint. |

**Transactions and failures.** A no-op update locks the room before processing a new turn. With proactive follow-ups enabled, the transcript and extraction job commit together before the routing and reply models run. A failure in the second transaction leaves them available. With follow-ups disabled, the transcript, tool effects, and reply share the original transaction, and a raised model or budget error rolls it back. A repeated event ID returns the saved snapshot. A transcription error is returned before the room turn starts. Postgres serializes writes per room, while SQLite's write lock can block other rooms while a foreground model call is in flight. Speech synthesis is a separate request. A speech error leaves the saved reply and transcript available.

Transcribe mode isolates note extraction in a savepoint. A provider timeout or exhausted tool budget rolls back the attempted notes while preserving the transcript entry.

## 5. CLI memory and connector control plane

**CLI runtime.** `python -m sabha` treats its supplied text or fixed-length Mac recording as a direct request. It calls the shared agent without the browser's room events and meeting prompt, passes a named session, and supplies the standup skill and any configured custom CLI skills. It stores standup state in `product.sqlite3` and compacted context in `agent.sqlite3`. The browser has its own room database and does not read either of these files.

**CLI memory compaction.** An archived turn is the speaker's input and the assistant's reply. When there are 16 raw turns beyond the most recent checkpoint, the CLI summarizes the oldest eight. It keeps up to four batch summaries and folds older summaries into a rolling one. The next prompt combines the rollup, remaining batch summaries, recent raw turns, and any pinned facts. The raw archive is retained. The browser currently gives its model recent transcript entries and scratchpad tools, without this compaction path.

**Connector loading.** The CLI reads `SABHA_CONNECTORS` or, when `SABHA_CONTROL_DSN` is set, loads connector rows for `SABHA_ACCOUNT_ID`. It namespaces the session with that account ID in Postgres configuration mode. Disabled connectors neither instantiate an adapter nor discover tools. Enabled entries map a `kind` to a factory, resolve credential references from the environment, and prefix tool names with the registered connector name. Supported adapters are:

- **Brave Search.** Public query with up to five results.
- **Jira Cloud.** Read-only issue lookup and paginated JQL search.
- **MCP.** Streamable HTTP server. The adapter discovers tools, exposes only explicitly allowlisted names, and opens a fresh connection when invoking a tool.

**Control-plane tables.** `sabha_control` holds accounts, users, memberships, external identity mappings, workspace settings, admin sessions, and account-scoped connector registrations. Sessions store only the hash of an expiring access code. Connector records keep metadata, enablement, an operator-approval flag, a tool allowlist, and environment-variable references provisioned by the operator. The CLI initializes the schema, creates workspaces, grants memberships, issues admin sessions, and approves registrations by provisioning them.

```mermaid
sequenceDiagram
    participant O as Operator CLI
    participant P as Admin browser
    participant A as Admin API
    participant D as Postgres control plane
    O->>D: Grant role and save expiring access-code hash
    P->>A: Sign in with code
    A->>D: Find active owner or admin memberships
    A-->>P: HttpOnly session cookie
    P->>A: Load or edit selected workspace
    A->>D: Check session and scoped membership in transaction
    alt Authorized request
        A->>D: Read settings or apply workspace-scoped change
        D-->>A: Settings and connector metadata
        A-->>P: Result without credential references
    else Workspace access missing
        A-->>P: Workspace not found
    end
```

Workspace admins can save inactive connector drafts. The production URL, credentials, and tool allowlist are reviewed by an operator. Admins can enable and disable approved connectors. Settings for the agent, transcription, spoken replies, meeting mode, and Entra directory are stored as preferences. The local room uses its server configuration. Entra sign-in and the connection from workspace configuration to the meeting runtime are not built yet.

The admin overview derives connector counts, sign-in status, and provider labels from the authenticated workspace response. The sidebar uses page fragments for navigation. Light is the workspace default. The browser remembers an explicit Light, Dark, or System choice locally.

The Meetings page lists workspace rooms and reads the original transcript, notes, and standup blockers from the room store. Notes can jump to the source transcript entry. The admin session issues a second HttpOnly cookie limited to room API paths. Every room-specific API resolves the stored workspace before a read or write, then verifies the session and current owner/admin membership. Sign-out revokes access to both paths. Anonymous demo rooms still use the local demo flow.

The Calendar page saves manually entered Teams invitations in `sabha_control.teams_invites`. It validates Teams meeting URLs at input and opens them only on an explicit user click. Calendar sync and bot attendance are planned. See the [Teams pilot plan](teams-pilot.md) for Graph permissions, invitation rules, and how provider transcripts will populate the same library.

## 6. Boundaries to keep in mind

- Browser room IDs and demo participant IDs are routing identifiers. Account membership, login, and tenant authorization are not enforced by the browser application.
- The CLI can call configured connector tools. The browser agent currently has standup, notes, and scratchpad tools. The room delivers scheduled blocker follow-ups in-app. External reminder delivery and ticket writes are planned.
- Tenant authorization applies to the admin API and workspace rooms. Participant-scoped invites, team member access, and database-level tenant enforcement remain shared pilot gates.
- Teams transport, shared-mic speaker attribution, and partial transcription are pending. Interruption is wired in the browser, with live acoustic and timing checks tracked in the [design checklist](design-checklist.md).
