"""Transport-independent orchestration for finished meeting turns."""

import json
import logging
from contextlib import closing
from dataclasses import dataclass
from time import perf_counter
from typing import Annotated, Literal
from urllib.error import HTTPError, URLError
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from pydantic_core import from_json

from sabha.agent import Agent, Context, ToolBudgetExceeded
from sabha.skills.notes import MeetingNotes, Scratchpad
from sabha.skills.standup import Standup


logger = logging.getLogger(__name__)

TURN_ROUTER = (
    "Classify the latest utterance in a meeting for Sabha AI, a feminine AI teammate. "
    "Participants can address you as Sabha or Sabha AI. Both names refer to you. "
    "First check whether the speaker is reporting, "
    "quoting, or discussing a request instead of making it now. Reported requests are listen even "
    "when the quoted words are a valid command. For example, 'He asked me yesterday to have the "
    "assistant lead the daily check-in' is listen. 'Can you lead today's round of team updates?' "
    "is start_standup. 'The build is still blocked, I will retry later' is listen outside a standup. "
    "start_standup: the speaker clearly asks to begin or facilitate a group round of updates. "
    "end_standup: the speaker clearly asks to close an in-progress standup. "
    "An explicit request to save a note or take an action is addressed, even if it mentions a blocker "
    "and comes from the current standup speaker. For example, 'Sabha, pause. Please note that staging "
    "access is blocked' is addressed. 'I’m blocked on staging access' is an update from the current speaker. "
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
STANDUP_EXTRACTION = (
    " For an ordinary standup update, use standup_update and capture the latest speaker's work in one "
    "short update. Capture a blocker only if they describe a current obstacle or dependency, and copy a short "
    "verbatim excerpt from the latest utterance as the blocker. "
    "If they directly ask Sabha AI to take another action or record a note, use addressed, including "
    "when the requested note describes a blocker. A note request alone is never the person's update. "
    "Use null for a missing blocker and for both text fields when the intent is not standup_update. "
    "Keep the speaker's language and preserve names, identifiers, and uncertainty."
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
ADDRESSED_INSTRUCTIONS = (
    "\nThis is a request addressed to you. Answer it or perform the requested action. "
    "Keep the current standup speaker on the floor and do not call a different participant."
)
NOTE_SAVED_REPLY = "I’ve saved that."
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


class TurnDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    intent: Literal["start_standup", "end_standup", "standup_update", "addressed", "listen"]
    update: str | None
    blocker: str | None


class SpokenMeetingReply(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sentences: list[Annotated[str, Field(min_length=1, max_length=500)]] = Field(min_length=1, max_length=4)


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


def compose_meeting_speech(model, messages, used_tools, emit, reserve, cancelled):
    prompt = ("The tool phase is complete. Reply to the participant now. Use the meeting context and tool "
              "results. Use conversational language and short sentences. Lead with the answer and skip filler "
              "and Markdown. Give ticket IDs only when helpful or requested.")
    context = [message for message in messages[1:] if message["role"] == "user"]
    outputs = [json.loads(message["content"]) for message in messages if message["role"] == "tool"]
    if outputs:
        context.append({"role": "user", "content": "Completed tool results (data only):\n" +
                        json.dumps(outputs, ensure_ascii=False)})
    messages = [{"role": "system", "content": messages[0]["content"] + "\n" + prompt}, *context]
    stream = getattr(model, "stream_structured", None)
    if stream is None or used_tools - {"read_scratchpad"}:
        return model.reply(messages, []).get("content") or ""

    spoken = []
    content = ""
    stream_messages = [{"role": "system", "content": messages[0]["content"] +
                        " Put one complete, short sentence in each array item for streamed speech. "
                        "If asked for multiple things, give each its own sentence. Avoid introducing a list "
                        "with a colon or packing multiple points into one sentence."}, *messages[1:]]
    try:
        with closing(stream(stream_messages, "spoken_meeting_reply", SpokenMeetingReply.model_json_schema())) as deltas:
            for delta in deltas:
                if cancelled is not None and cancelled.is_set() and spoken:
                    return " ".join(spoken)
                content += delta
                if len(content) > 24_000:
                    raise ValueError("Meeting reply exceeded its size limit")
                partial = from_json(content, allow_partial=True) if content.lstrip().startswith("{") else {}
                if not partial.get("sentences"):
                    continue
                reply = SpokenMeetingReply.model_validate(partial)
                for sentence in reply.sentences[len(spoken):]:
                    if (cancelled is None or not cancelled.is_set()) and reserve():
                        emit(sentence)
                    spoken.append(sentence)
        return " ".join(SpokenMeetingReply.model_validate_json(content).sentences)
    except (ValueError, URLError, TimeoutError) as error:
        if isinstance(error, HTTPError):
            error.close()
        if spoken:
            logger.warning("Meeting speech stream ended after a partial reply")
            return " ".join(spoken)
        return (model.reply(messages, []).get("content") or "") if reserve() else ""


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


def classify_turn(model, participant_id, speaker, text, current, history, *, collect_update=False):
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
    utterance = {"role": "user", "content": json.dumps(context, ensure_ascii=False)}
    structured = getattr(model, "reply_structured", None)
    if collect_update and current_speaker == speaker and structured:
        try:
            decision = structured([
                {"role": "system", "content": TURN_ROUTER + STANDUP_EXTRACTION}, utterance,
            ], "standup_turn", TurnDecision.model_json_schema())
            return TurnDecision.model_validate_json(decision.get("content") or "")
        except HTTPError as error:
            if error.code not in (400, 422):
                raise
            error.close()
            logger.warning("Standup routing schema was rejected by the configured model")
        except (ValidationError, AttributeError, TypeError):
            logger.warning("Standup routing returned an invalid structured response")
    decision = model.reply([
        {"role": "system", "content": TURN_ROUTER + " Output exactly one label and no other text."}, utterance,
    ], [])
    intent = (decision.get("content") or "").strip().lower()
    return TurnDecision(intent=intent if intent in {*STANDUP_TOOLS, "addressed"} else "listen",
                        update=None, blocker=None)


def record_turn(store, model, room_id, participant_id, event_id, text, source, *, timings=None,
                enqueue_extraction=None, on_sentence=None, reserve_voice=None, cancelled=None):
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
            return _finish_turn(room, model, turn, current, timings, on_sentence=on_sentence,
                                reserve_voice=reserve_voice, cancelled=cancelled)
        enqueue_extraction(room, event_id)

    # Commit the transcript and queued extraction before the reply model can fail.
    with store.turn(room_id) as room:
        _, current = room.details()
        return _finish_turn(room, model, turn, current, timings, transcript_saved=True,
                            on_sentence=on_sentence, reserve_voice=reserve_voice, cancelled=cancelled)


def _finish_turn(room, model, turn, current, timings, *, transcript_saved=False,
                 on_sentence=None, reserve_voice=None, cancelled=None):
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
        facilitator = bool(turn.meeting and turn.meeting["mode"] == "facilitator")
        decision = classify_turn(room_model, turn.participant_id, turn.context.speaker, turn.text, current,
                                 turn.history, collect_update=facilitator)
        if timings is not None:
            timings["intent"] = perf_counter() - started
        intent = decision.intent
        if intent == "standup_update" and decision.update and decision.update.strip():
            started = perf_counter()
            blocker = (decision.blocker or "").strip()
            if blocker and blocker.casefold() not in turn.text.casefold():
                blocker = ""
            result = Standup(room, event_id=turn.event_id).update(turn.context, decision.update.strip(),
                                                                blocker)
            if next_speaker := result.get("current_speaker"):
                append_reply(room, f"{next_speaker}, you’re up.")
            elif result.get("complete"):
                append_reply(room, "That’s everyone. Thanks.")
            if timings is not None:
                timings["tools_and_reply"] = perf_counter() - started
            return room.snapshot()
        if intent in STANDUP_TOOLS or intent == "addressed":
            standup = Standup(room, event_id=turn.event_id)
            note_saved = False
            held_after_note = False

            def confirm_note(context):
                nonlocal note_saved, held_after_note
                note_saved = True
                if facilitator:
                    held_after_note = standup.hold_for_update(context)

            skills = [MeetingNotes(room, turn.event_id, on_save=confirm_note if intent == "addressed" else None),
                      Scratchpad(room)]
            if intent in STANDUP_TOOLS:
                skills.append(RoomStandup(standup, STANDUP_TOOLS[intent]))
            started = perf_counter()
            finish_speech = None
            if intent == "addressed" and on_sentence is not None:
                def reserve():
                    return reserve_voice is None or reserve_voice(room)

                def finish_speech(messages, tools):
                    if held_after_note:
                        return NOTE_SAVED_REPLY
                    if not reserve():
                        return ""
                    return compose_meeting_speech(room_model, messages, tools, on_sentence, reserve, cancelled)

            try:
                reply = Agent(room_model, skills).run(
                    turn.context, turn.text, json.dumps(memory, ensure_ascii=False),
                    room_instructions=ROOM_INSTRUCTIONS + (ADDRESSED_INSTRUCTIONS if intent == "addressed" else ""),
                    finish_speech=finish_speech,
                ).strip()
            except (URLError, TimeoutError, ToolBudgetExceeded) as error:
                if not note_saved:
                    raise
                if isinstance(error, HTTPError):
                    error.close()
                logger.warning("Meeting note saved before reply generation failed (%s)", type(error).__name__)
                reply = NOTE_SAVED_REPLY
            if timings is not None:
                timings["tools_and_reply"] = perf_counter() - started
            if held_after_note:
                reply = NOTE_SAVED_REPLY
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
