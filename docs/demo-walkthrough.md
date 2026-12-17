# Sabha AI workspace walkthrough

Sabha AI follows a blocker after the meeting. When its tracked dependencies clear, it asks the affected speaker if work can resume and shows the meeting excerpt and resolution that prompted it.

## Take the guided tour

The first visit to the dashboard starts a tour. It highlights what to click next, explains each part, and moves on by itself when you do the thing it asks. Select **Tour** to start it again or the close button to leave it.

1. Read what the team is stuck on, then open **Integrations**. Jira and GitLab are connected. Switch one off and Sabha AI loses its tools in the meeting.
2. Open **Ask Sabha AI** and ask what is blocking the Checkout rollout. The answer cites the records it used.
3. Open the demo room and join with a name. Four simulated teammates, Maya, Priya, Lee and Aarav, are there. They are marked, they speak from their own tickets, and they cannot act on anything.
4. Start the meeting. Sabha AI opens it in her own words and asks each person for an update. Give yours when it is your turn.
5. Ask her to do something: "Sabha, create a ticket for the flaky checkout test and assign it to Lee." She picks Jira or GitLab, calls its tool, creates the ticket straight away, and posts a card with its key, project, assignee and status. The card also appears under **Actions**.
6. Go back to the workspace. The ticket is at the top of **Tickets**, and the same records answer Ask Sabha AI.

Her wording changes from run to run because the model writes it. Questions in the middle of the standup are answered without ending the round. If you switch Jira off first, she says she cannot create it there and offers GitLab.

## The first 60 seconds

| Time | What you do | What it proves |
| --- | --- | --- |
| 0–20 s | Open the workspace dashboard. Choose **Ask Sabha AI** and ask for Checkout’s status. Open a ticket or meeting citation. | The answer combines current ticket status and recorded context. |
| 20–40 s | Select **Open demo room** to see the actual meeting room. Close it and resolve **Staging access** from the dashboard. | The meeting and dashboard share one isolated workspace. The server observes the resolution with the meeting closed. |
| 40–60 s | Ask what Checkout should do next. Try a second topic such as search latency or the support handoff. | Checkout is ready to verify, Payments still waits, and Sabha AI can reason over other recorded work. |

The public-facing demo uses the workspace dashboard, fictional tickets and meeting history, the real meeting room, and the background dependency publisher. Each run has its own fictional workspace. **Ask Sabha AI** accepts typed or spoken questions when providers are configured. [Launch instructions](../README.md#try-sabha-ai)

On **Overview**, the blocker chart counts open and resolved items. **Needs attention** surfaces open prerequisites you can act on, and **Dependencies** shows which work is waiting on them. Use **Blockers**, **Notes**, and **Tickets** for the full records.

In **Ask Sabha AI**, use the gold microphone to start or stop voice, or type in the composer at the bottom. A gold glow indicates your speech and a rose glow indicates Sabha AI’s reply. Open **Sources** below an answer to inspect its evidence.

Try asking who owns the support handoff and who they report to. Open a roster citation, then use **People** to edit Lee’s manager and ask again. The demo stores both the ticket owner and reporting line in the same workspace database.

On December 11, Chromium verified both approval choices in isolated runs with the meeting tab closed. Each produced one message for the expected task. Approval replay produced zero duplicates and an approval ID from one run was rejected by the other. The evidence opened and focused the original transcript excerpt. The mobile view had no horizontal overflow and named interactive controls at 375 CSS px. The Postgres probe also verified that two prerequisites must both resolve and that concurrent publication still produces one notification.

On December 13, Chromium replayed the same spoken question before and after staging access was cleared. The live OpenAI transcription, answer, and speech path returned two different sourced answers and played both. From the last voiced fixture frame to the browser playback event, the two samples took 6.51 s and 5.12 s. The rehearsal injected audio frames at the browser capture boundary. The physical mic and Sarvam timing remain separate verification tasks.

The dashboard-first browser rehearsal loaded six tickets, four blockers, and three pinned notes. It opened the real meeting room, then used live OpenAI for typed Checkout and search latency questions. Resolving staging access changed Checkout to ready for verification. The search citation opened the corresponding meeting transcript. The Q&A view fit at 375 CSS pixels.

## Try a blocker from your own demo meeting

1. Open the demo room and start in **Transcribe** mode. Enter a fictional update with a blocker. Have a second participant describe the prerequisite as a separate obstacle.
2. Close the room and refresh the dashboard. Under **Blocker dependencies**, use **Link two blockers** to connect the work and the prerequisite, then resolve the prerequisite.
3. Open the meeting record. The follow-up shows when the prerequisite was marked resolved and lets you open both transcript excerpts. Ask Sabha AI about the new blocker to see the current status and its sources.

To repeat the typed acceptance cases against a voice-enabled server, run `python3 scripts/rehearse_demo_questions.py --base-url http://127.0.0.1:8001 --repeats 3`. The script creates a separate fictional workspace per run and reports HTTP elapsed time. Browser playback has its own timing check.

## Pick the voice by listening

Compare Zarina, Simran, and Roopa with the same lines, volume, and playback device. Include a participant name, a short interruption, and one Hinglish line. Listen for believable emphasis and pauses, name pronunciation, and whether the cadence matches a calm colleague. Start the in-room test with Simran at `0.95` pace and compare it against your favorite clip at `1.0`. Try Eleven v4 Turbo as an output-only comparison if you have credentials and Sarvam still sounds flat. The initial Sarvam audition is unverified against live audio in this workspace. [Voice audition commands](../README.md#audition-the-room-voice) · [Sarvam voice catalog](https://docs.sarvam.ai/api/api-guides-tutorials/text-to-speech/voices) · [ElevenLabs models](https://elevenlabs.io/docs/overview/models)
