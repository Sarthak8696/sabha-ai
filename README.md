# Sabha AI

Sabha is a meeting teammate you can ask to draft a ticket, capture a decision, or run a standup. It replies in chat by default. Spoken replies are optional in either workflow.

## First workflows

1. **Delegate a task.** Say or type “Sabha, create a ticket for that.” Sabha uses the recent discussion, asks which topic you mean if needed, and drafts a ticket with a supporting excerpt. Approve the draft to create an issue. The wrap-up links to it.
2. **Run a standup.** Ask “Sabha, run the standup.” Sabha opens the round, calls on people in turn, collects updates and blockers, and shares a wrap-up. It can do this entirely in chat. Once blocker history is implemented, it can ask about an unresolved blocker from an earlier standup. People can still delegate tasks during the round.

## Build order

1. Prove Teams join, speaker-labeled transcript delivery, and a fixed acknowledgement in meeting chat. Test one audible line independently.
2. Build a browser room with two sample discussion topics and typed input. Prove request, clarification, draft, approval, and wrap-up using a demo issue board.
3. Add the standup skill with explicit start and stop, participant turns, blocker capture, and a wrap-up. Use the same chat and artifact workflow during the standup.
4. Add browser push-to-talk and connect Teams if the transport test passes. Verify the public demo with someone outside the project.
5. Add second-meeting blocker follow-up. Add decision documents and editable diagrams once the core workflows are reliable.

## Submission baseline

This repository starts on November 29, 2026. An earlier personal prototype explored meeting transport and turn-taking. This baseline uses that spike as background and imports none of its code or Git history.
