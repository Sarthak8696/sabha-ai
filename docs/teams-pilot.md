# Sabha AI in Microsoft Teams

The admin Calendar saves Teams invitations and opens the join link for an operator. The Meetings library saves records for browser rooms opened from a workspace. The Teams transport pilot will write provider transcripts and notes into the same meeting library.

## Join paths

| Path | What the user does | What Sabha AI needs |
| --- | --- | --- |
| Join a test meeting by link | An operator selects a saved Teams invite and requests an immediate bot join. | An approved meeting-bot provider, a visible bot name, and an organizer who admits the bot when required. Attendee accepts a meeting URL for immediate or scheduled joins. |
| Invite Sabha AI in advance | The organizer invites a dedicated, connected Outlook mailbox to the meeting. | Microsoft OAuth consent lets the calendar integration find invitations sent to that mailbox. Sabha AI checks the specific occurrence and schedules its meeting bot. |
| Ask Sabha AI to join during a call | A participant uses `@Sabha AI join` in a Teams meeting chat where the app is installed. | A Teams chat app handles the mention, checks the requester and the meeting context, and requests the same join operation. The chat app and the participant who carries audio have separate registration and permissions. |

Microsoft Graph exposes an event's Teams join URL through `onlineMeeting.joinUrl`. Attendee documents Outlook sync and scheduling with `join_at`. Microsoft Teams supports mentions in eligible app-enabled chats and lets organizers or tenant policies approve or block external bots. [Graph event reference](https://learn.microsoft.com/en-us/graph/api/resources/event?view=graph-rest-1.0) · [Attendee calendar integration](https://docs.attendee.dev/guides/calendarintegration) · [Attendee scheduled bots](https://docs.attendee.dev/guides/scheduledbots) · [Teams meeting chat apps](https://learn.microsoft.com/en-us/microsoftteams/platform/apps-in-teams-meetings/build-extensible-conversation-for-meeting-chat) · [Teams external bot policy](https://learn.microsoft.com/en-us/microsoftteams/manage-external-bots)

## Verification sequence

1. **Join a controlled Teams meeting by link.** Use a tenant that allows the pilot and a meeting with consenting participants. Verify lobby admission, a visible Sabha AI participant, speaker-attributed transcript delivery, and one audible line. Verify that rejection, timeout, and leaving are reported correctly.
2. **Connect an invitation mailbox.** Start with one explicitly connected Outlook mailbox per pilot workspace. Prefer the meeting provider's calendar sync if it passes the proof. Limit calendar access to the mailbox. Test acceptance, declined and canceled invitations, rescheduling, recurring events, and removing calendar consent. Keep auto-join off until an owner opts in, and schedule only meetings explicitly addressed to the configured mailbox.
3. **Handle an on-demand Teams chat mention.** Install the app in a test meeting. Resolve the organizer's meeting ID or join link from authorized context. Verify who can request a join and that calling a bot by name in conversation does not accidentally schedule attendance.
4. **Resolve every join path to the same meeting record.** Persist provider IDs with workspace and calendar occurrence identifiers. Deduplicate concurrent invites or join requests for the same occurrence. Ingest signed provider transcript events once, preserve order and speaker attribution, and show the record under Meetings with notes and source excerpts.

Calendar authorization, in-meeting chat installation, and audio transport can be tested independently. A tenant may allow a Teams app in chat and still require lobby approval for its audio participant.
