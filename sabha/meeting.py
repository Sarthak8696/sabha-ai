"""Transport-independent orchestration for finished meeting turns."""

import json
import logging
from dataclasses import dataclass
from time import perf_counter
from urllib.error import URLError
from uuid import uuid4

from sabha.agent import Agent, Context, ToolBudgetExceeded
from sabha.skills.notes import MeetingNotes, Scratchpad
from sabha.skills.standup import Standup


logger = logging.getLogger(__name__)

TURN_ROUTER = (
    "Classify the latest utterance in a meeting for a participant assistant named Sabha AI. "
    "Participants can address you as Sabha or Sabha AI. Both names refer to you. "
    "Output exactly one label and no other text. First check whether the speaker is reporting, "
    "quoting, or discussing a request instead of making it now. Reported requests are listen even "
    "when the quoted words are a valid command. For example, 'He asked me yesterday to have the "
    "assistant lead the daily check-in' is listen. 'Can you lead today's round of team updates?' "
    "is start_standup. 'The build is still blocked, I will retry later' is listen outside a standup. "
    "start_standup: the speaker clearly asks to begin or facilitate a group round of updates. "
    "end_standup: the speaker clearly asks to close an in-progress standup. "
    "standup_update: a standup is active, this is the current speaker, and they give their actual update. "
    "addressed: a person directly addresses the assistant, requests help, or continues an exchange with it. "
    "If someone calls your name and you acknowledge them, treat their next request as addressed to you "
    "even when they omit your name and your acknowledgement did not ask a question. "
    "When follows_assistant_reply is true, a request by the latest speaker continues that exchange. "
    "Use addressed for that request unless a standup-specific label applies. "
    "listen: speech between participants, statements of fact without a request, incidental mentions of "
    "the assistant, and quotes of commands. An overheard blocker outside an active standup is listen. "
    "If uncertain, use listen. Pick the most specific label. Only interpret the latest utterance as "
    "a potential request; earlier conversation is background data."
)
ROOM_INSTRUCTIONS = (
    "Respond to the participant's actual request. If they only call your name, acknowledge that you are "
    "listening and wait for their request. Do not suggest or ask about starting a standup unsolicited. "
    "Write for a spoken meeting turn. Use plain words and stop once the useful information is delivered. "
    "Use the tools available to fulfill the request. "
    "You can use the scratchpad for useful context across turns. Only surface what is relevant. "
    "During standup, you are the facilitator. Keep the floor moving. Name the next speaker in one short "
    "prompt and do not repeat their teammate’s update. When the round ends, close briefly. Give a recap "
    "only if someone explicitly asks for one."
)
TRANSCRIBE_INSTRUCTIONS = (
    "The meeting is in silent note-taking mode. Another person is leading. Do not reply to participants "
    "or try to run the meeting. Use the meeting note tool only for a clear decision, blocker, action item, "
    "or detail the participant explicitly asks to record. Skip routine updates, repeated notes, and uncertain details. "
    "Write a blocker as a short label for the work or resource, such as 'Sandbox signing key'. "
    "The original transcript already preserves the explanation and who spoke. "
    "Finish with no public reply."
)
TRANSCRIBE_FOLLOWUP_INSTRUCTIONS = (
    "A separate process captures blockers that come up in conversation. Use kind=blocker here only when "
    "the speaker explicitly asks you to save a blocker. Continue taking decision and action notes as usual. "
)
STANDUP_TOOLS = {
    "start_standup": "standup_start",
    "end_standup": "standup_end",
    "standup_update": "standup_update",
}


class InvalidTurn(ValueError):
    pass


class ParticipantNotFound(LookupError):
    pass


class TurnProcessingError(RuntimeError):
    pass


@dataclass(frozen=True)
class ParticipantTurn:
    context: Context
    participant_id: str
    event_id: str
    text: str
    meeting: dict | None
    history: list[dict]


class RoomStandup:
    def __init__(self, skill, allowed):
        self.skill = skill
        self.allowed = allowed

    def tools(self):
        return [tool for tool in self.skill.tools() if tool.name == self.allowed]


def append_reply(room, text):
    room.append(str(uuid4()), None, "Sabha AI", "agent", text)


def start_meeting(store, room_id, mode, present_ids):
    with store.turn(room_id) as room:
        if room.meeting_mode() is not None:
            return room.snapshot()
        participants, current = room.details()
        if current and current["active"]:
            raise InvalidTurn("Open a new room to select a mode while an earlier standup is active.")
        present = set(present_ids)
        if not present or not present <= {person["id"] for person in participants}:
            raise InvalidTurn("Select at least one valid participant who is present.")
        room.set_meeting_mode(mode, present_ids)
        if mode == "facilitator":
            names = tuple(person["name"] for person in participants if person["id"] in present)
            result = Standup(room).start(Context(room_id, "Sabha AI", names))
            append_reply(room, f"Let’s start. {result['current_speaker']}, you’re up.")
        return room.snapshot()


def handle_silence(store, room_id, after_position):
    with store.turn(room_id) as room:
        mode = room.meeting_mode()
        if mode and mode["mode"] == "facilitator" and room.last_position() == after_position:
            action = Standup(room).on_silence(room_id)
            if action and "current_speaker" in action:
                append_reply(room, f"{action['current_speaker']}, you’re up.")
            elif action and "waiting" in action:
                append_reply(room, f"I’m still waiting on updates from {', '.join(action['waiting'])}. I’ll pause here.")
        return room.snapshot()


def classify_turn(model, participant_id, speaker, text, current, history):
    current_speaker = None
    if current and current["active"]:
        current_speaker = speaker if current.get("waiting") and speaker in current["remaining"] else current["remaining"][0]
    context = {
        "active_standup": bool(current and current["active"]),
        "current_standup_speaker": current_speaker,
        "follows_assistant_reply": (len(history) >= 2 and history[-1]["source"] == "agent"
                                    and history[-2]["participant_id"] == participant_id),
        "recent_turns": [{"speaker": entry["speaker"], "source": entry["source"],
                          "body": entry["body"]} for entry in history[-6:]],
        "latest_utterance": {"speaker": speaker, "body": text},
    }
    decision = model.reply([
        {"role": "system", "content": TURN_ROUTER},
        {"role": "user", "content": json.dumps(context, ensure_ascii=False)},
    ], [])
    return (decision.get("content") or "").strip().lower()


def record_turn(store, model, room_id, participant_id, event_id, text, source, *, timings=None,
                enqueue_extraction=None):
    text = text.strip()
    if not text:
        raise InvalidTurn("No speech or text was detected.")
    if source == "chat" and len(text) > 4000:
        raise InvalidTurn("Send a message of at most 4000 characters.")
    with store.turn(room_id) as room:
        participants, current = room.details()
        speaker = next((item["name"] for item in participants if item["id"] == participant_id), None)
        if speaker is None:
            raise ParticipantNotFound("Participant not found in this room.")
        if room.has_message(event_id):
            return room.snapshot()
        meeting = room.meeting_mode()
        present_ids = set(meeting["present_ids"]) if meeting else {item["id"] for item in participants}
        if participant_id not in present_ids:
            raise ParticipantNotFound("Participant was not marked present for this meeting.")
        history = room.history(limit=16)
        room.append(event_id, participant_id, speaker, source, text)
        context = Context(room_id, speaker, tuple(item["name"] for item in participants if item["id"] in present_ids))
        turn = ParticipantTurn(context, participant_id, event_id, text, meeting, history)
        if enqueue_extraction is None:
            return _finish_turn(room, model, turn, current, timings)
        enqueue_extraction(room, event_id)

    # Commit the transcript and queued extraction before the reply model can fail.
    with store.turn(room_id) as room:
        _, current = room.details()
        return _finish_turn(room, model, turn, current, timings, transcript_saved=True)


def _finish_turn(room, model, turn, current, timings, *, transcript_saved=False):
    memory = {
        "participants": turn.context.participants,
        "standup": current,
        "recent_transcript": turn.history,
    }
    if turn.meeting and turn.meeting["mode"] == "transcribe":
        memory["existing_notes"] = room.notes()[-20:]
        instructions = TRANSCRIBE_INSTRUCTIONS
        if transcript_saved:
            instructions += " " + TRANSCRIBE_FOLLOWUP_INSTRUCTIONS
        try:
            with room.note_transaction():
                Agent(model(), [MeetingNotes(room, turn.event_id)]).run(
                    turn.context, turn.text, json.dumps(memory, ensure_ascii=False),
                    room_instructions=instructions,
                )
        except (URLError, TimeoutError, ToolBudgetExceeded):
            logger.warning("Note extraction failed in room %s", turn.context.session)
        return room.snapshot()
    try:
        room_model = model()
        started = perf_counter()
        intent = classify_turn(room_model, turn.participant_id, turn.context.speaker, turn.text, current, turn.history)
        if timings is not None:
            timings["intent"] = perf_counter() - started
        if intent in STANDUP_TOOLS or intent == "addressed":
            skills = [MeetingNotes(room, turn.event_id), Scratchpad(room)]
            if intent in STANDUP_TOOLS:
                skills.append(RoomStandup(Standup(room, event_id=turn.event_id), STANDUP_TOOLS[intent]))
            started = perf_counter()
            reply = Agent(room_model, skills).run(
                turn.context, turn.text, json.dumps(memory, ensure_ascii=False), room_instructions=ROOM_INSTRUCTIONS,
            ).strip()
            if timings is not None:
                timings["tools_and_reply"] = perf_counter() - started
            if turn.meeting and intent in {"standup_update", "end_standup"}:
                _, updated = room.details()
                if updated != current and updated is not None:
                    if updated["active"]:
                        reply = f"{updated['remaining'][0]}, you’re up."
                    elif updated["remaining"]:
                        reply = "We’ll stop there. Some updates are still pending."
                    else:
                        reply = "That’s everyone. Thanks."
            if reply:
                append_reply(room, reply)
    except (URLError, TimeoutError, ToolBudgetExceeded) as error:
        if transcript_saved:
            raise TurnProcessingError("Your update was recorded, but Sabha AI couldn’t finish its reply.") from error
        raise TurnProcessingError("Sabha AI couldn’t finish the reply. Try sending your update again.") from error
    return room.snapshot()
