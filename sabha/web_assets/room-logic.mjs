// Pure helpers for the meeting room: who is asked to speak next, where action cards go,
// and which lines are read aloud. Nothing here touches the page.

const lastPosition = room => room?.messages?.at(-1)?.position ?? 0;

/** The teammate who holds the floor, unless this exact moment was already tried. */
export function nextTeammateTurn(room, attempted) {
  const floor = room?.floor;
  if (!floor) return null;
  const key = `${floor.participant_id}:${lastPosition(room)}`;
  return attempted.has(key) ? null : { participantId: floor.participant_id, key };
}

/**
 * Where each action card is drawn. A card follows Sabha's reply to the message that caused it, or the message
 * itself when Sabha said nothing. A card whose message is not in the transcript is returned as loose, not lost.
 */
export function placeActions(messages, actions) {
  const after = new Map();
  const loose = [];
  for (const action of actions ?? []) {
    const index = messages.findIndex(entry => entry.id === action.event_id);
    if (index < 0) {
      loose.push(action);
      continue;
    }
    const reply = messages.slice(index + 1).find(entry => entry.source === "agent");
    const anchor = (reply ?? messages[index]).id;
    after.set(anchor, [...(after.get(anchor) ?? []), action]);
  }
  return { after, loose };
}

/** Lines said after a position that should be read aloud: Sabha always, a teammate only with a voice. */
export function spokenSince(room, position) {
  const voiced = new Set(room?.voiced_participants ?? []);
  return (room?.messages ?? []).filter(entry => entry.position > position
    && (entry.source === "agent" || (entry.source === "teammate" && voiced.has(entry.participant_id))));
}

export function trackerName(tracker) {
  return tracker === "gitlab" ? "GitLab" : tracker === "jira" ? "Jira" : tracker.charAt(0).toUpperCase() + tracker.slice(1);
}
