"""Transport-independent orchestration for finished meeting turns.

Every event in a room (a participant speaking, the meeting opening, a quiet timeout) runs one
agent loop. Opening the round and moving it on after a quiet timeout are applied in code, and a
spoken update is recorded by the model's tool call, but every word Sabha AI says is the model's.
"""

import json
from contextlib import closing
from typing import Annotated, Literal
from pydantic import BaseModel, ConfigDict, Field
from pydantic_core import from_json
import logging
from dataclasses import dataclass
from time import perf_counter
from urllib.error import URLError
from uuid import uuid4

from sabha.agent import Agent, Context, ToolBudgetExceeded
from sabha.prompts import room_prompt, spoken
from sabha.skills.floor import Floor
from sabha.skills.notes import MeetingNotes, Scratchpad
from sabha.skills.standup import Standup
from sabha.teammates import persona_context, teammate_reply


logger = logging.getLogger(__name__)


class SpokenMeetingReply(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sentences: list[Annotated[str, Field(min_length=1, max_length=500)]] = Field(min_length=1, max_length=4)

MODEL_FAILURES = (URLError, TimeoutError, ToolBudgetExceeded)
EVENT_SPEAKER = "Room event"


class InvalidTurn(ValueError):
    pass


class ParticipantNotFound(LookupError):
    pass


class TurnProcessingError(RuntimeError):
    pass


class TeammateTurnNotOpen(InvalidTurn):
    pass


@dataclass(frozen=True)
class ParticipantTurn:
    context: Context
    participant_id: str
    event_id: str
    text: str
    meeting: dict | None
    history: list[dict]
    present: list[dict]


def append_reply(room, text):
    room.append(str(uuid4()), None, "Sabha AI", "agent", text)


def _label(person):
    return f"{person['name']} ({person['role']})" if person.get("role") else person["name"]


def _facts(mode, present, standup, **extra):
    return {"mode": mode, "present": [_label(person) for person in present], "standup": standup, **extra}


def room_facts(room):
    """The facts the facilitator's prompt is built from: who is present and where the standup stands."""
    participants, current = room.details()
    present_ids = room.present_ids()
    return _facts("facilitator", [person for person in participants if person["id"] in present_ids], current)


def _memory(room, present, standup, history):
    return {"participants": [person["name"] for person in present], "standup": standup,
            "recent_transcript": history, "open_blockers": room.open_blocker_titles()}


def _room_event(room, model, event, present):
    """Let the model speak about something that happened in the room rather than something said."""
    _, current = room.details()
    context = Context(room.room_id, EVENT_SPEAKER, tuple(person["name"] for person in present))
    facts = _facts("facilitator", present, current)
    reply = Agent(model(), [Standup(room)]).run(
        context, event, json.dumps(_memory(room, present, current, room.history(limit=16)), ensure_ascii=False),
        system=lambda tools: room_prompt("facilitator", tools, facts),
    )
    line = spoken(reply)
    if line:
        append_reply(room, line)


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


def meeting_started_event(first):
    return (f"meeting_started: the standup just opened in facilitator mode and {first} is first to speak. "
            f"Welcome the group and ask {first} for their update.")


def start_meeting(store, model, room_id, mode, present_ids, *, announce=True):
    """Open the meeting. A live call passes announce=False because the model speaking on the call says the welcome."""
    with store.turn(room_id) as room:
        if room.meeting_mode() is not None:
            return room.snapshot()
        participants, current = room.details()
        if current and current["active"]:
            raise InvalidTurn("Open a new room to select a mode while an earlier standup is active.")
        chosen = set(present_ids)
        if not chosen or not chosen <= {person["id"] for person in participants}:
            raise InvalidTurn("Select at least one valid participant who is present.")
        room.set_meeting_mode(mode, present_ids)
        if mode == "facilitator":
            present = [person for person in participants if person["id"] in chosen]
            result = Standup(room).start(Context(room_id, "Sabha AI", tuple(person["name"] for person in present)))
            if announce:
                try:
                    _room_event(room, model, meeting_started_event(result["current_speaker"]), present)
                except MODEL_FAILURES as error:
                    raise TurnProcessingError("Sabha AI couldn’t open the meeting. Try starting it again.") from error
        return room.snapshot()


def live_opening(store, room_id, present_ids):
    """Open the standup for a live call, or pick it up where it was. Returns what the model on the call does first."""
    with store.connect() as db:
        fresh = store.room(db, room_id).meeting_mode() is None
    snapshot = start_meeting(store, None, room_id, "facilitator", present_ids, announce=False)
    if snapshot["meeting"]["mode"] != "facilitator":
        raise InvalidTurn("Sabha AI stays silent in transcription mode, so there is no call to join.")
    standup = snapshot["standup"]
    if fresh:
        return meeting_started_event(standup["remaining"][0])
    if standup and standup.get("waiting"):
        return ("call_resumed: the voice call reconnected while the round was paused, waiting for "
                f"{', '.join(standup['remaining'])}. Say you are back in one short sentence and ask who would like to go.")
    if standup and standup["active"]:
        up = standup["remaining"][0]
        return (f"call_resumed: the voice call dropped and reconnected while the standup was running, and {up} is "
                f"next to speak. Say you are back in one short sentence, then ask {up} for their update.")
    return ("call_resumed: the voice call reconnected after the standup had finished. Say hello in one short "
            "sentence and ask if anyone needs anything.")


def _quiet_round(room, after_position):
    """Move the round on if nobody has spoken since `after_position`. Returns what happened and who is present."""
    mode = room.meeting_mode()
    if not (mode and mode["mode"] == "facilitator" and room.last_position() == after_position):
        return None
    participants, before = room.details()
    quiet = before["remaining"][0] if before and before["active"] and not before.get("waiting") else None
    action = Standup(room).on_silence(room.room_id)
    if action and "current_speaker" in action:
        event = f"quiet_timeout: {quiet} did not respond, so the round moved on to {action['current_speaker']}."
    elif action and "waiting" in action:
        event = (f"quiet_timeout: nobody still to speak has answered ({', '.join(action['waiting'])}). "
                 "The round is paused and waiting for them.")
    else:
        return None
    return event, [person for person in participants if person["id"] in set(mode["present_ids"])]


def handle_silence(store, model, room_id, after_position):
    with store.turn(room_id) as room:
        if quiet := _quiet_round(room, after_position):
            event, present = quiet
            try:
                _room_event(room, model, event, present)
            except MODEL_FAILURES as error:
                raise TurnProcessingError("Sabha AI couldn’t follow up on the quiet room. Try again shortly.") from error
        return room.snapshot()


def live_silence(store, room_id, after_position):
    """The same, for a live call: the round moves on and the model on the call is told, in words, what happened."""
    with store.turn(room_id) as room:
        quiet = _quiet_round(room, after_position)
        return quiet[0] if quiet else None


def _admit(room, participant_id, source):
    participants, current = room.details()
    participant = next((item for item in participants if item["id"] == participant_id), None)
    if participant is None:
        raise ParticipantNotFound("Participant not found in this room.")
    teammate = participant.get("kind") == "teammate"
    if teammate and source != "teammate":
        raise InvalidTurn("Simulated teammates speak for themselves.")
    if source == "teammate" and not teammate:
        raise ParticipantNotFound("Teammate not found in this meeting.")
    return participants, current, participant, teammate


def _check_turn(room, participants, participant):
    meeting = room.meeting_mode()
    present_ids = set(meeting["present_ids"]) if meeting else {item["id"] for item in participants}
    if participant["id"] not in present_ids:
        raise ParticipantNotFound("Participant was not marked present for this meeting.")
    if participant.get("kind") == "teammate":
        floor = room.floor()
        if not floor or floor["participant_id"] != participant["id"]:
            raise TeammateTurnNotOpen(f"It isn’t {participant['name']}’s turn to speak.")
    return meeting, present_ids


def record_line(store, room_id, participant_id, event_id, text, source):
    """Put what a person or a simulated teammate said into the transcript. No model runs: on a live call the
    model on the call hears it for itself and decides what to do."""
    text = text.strip()
    if not text:
        raise InvalidTurn("No speech or text was detected.")
    if len(text) > 4000:
        raise InvalidTurn("Send a message of at most 4000 characters.")
    with store.turn(room_id) as room:
        participants, _, participant, _ = _admit(room, participant_id, source)
        if room.has_message(event_id):
            return
        _check_turn(room, participants, participant)
        room.append(event_id, participant_id, participant["name"], source, text)


def record_agent_line(store, room_id, event_id, text):
    """What Sabha AI said aloud on a live call."""
    text = text.strip()
    if not 1 <= len(text) <= 4000:
        raise InvalidTurn("Send a line of 1 to 4000 characters.")
    with store.turn(room_id) as room:
        if not room.has_message(event_id):
            room.append(event_id, None, "Sabha AI", "agent", text)


def record_turn(store, model, room_id, participant_id, event_id, text, source, *, timings=None,
                enqueue_extraction=None, connectors=None, on_sentence=None, reserve_voice=None, cancelled=None):
    text = text.strip()
    if not text:
        raise InvalidTurn("No speech or text was detected.")
    if source == "chat" and len(text) > 4000:
        raise InvalidTurn("Send a message of at most 4000 characters.")
    with store.turn(room_id) as room:
        participants, current, participant, teammate = _admit(room, participant_id, source)
        speaker = participant["name"]
        if room.has_message(event_id):
            return room.snapshot()
        meeting, present_ids = _check_turn(room, participants, participant)
        if teammate:
            connectors = None  # A teammate talking cannot make Sabha AI act in a tracker.
        history = room.history(limit=16)
        room.append(event_id, participant_id, speaker, source, text)
        present = [item for item in participants if item["id"] in present_ids]
        context = Context(room_id, speaker, tuple(item["name"] for item in present),
                          event_id=event_id, utterance=text)
        turn = ParticipantTurn(context, participant_id, event_id, text, meeting, history, present)
        if enqueue_extraction is None:
            return _finish_turn(room, model, turn, current, timings, connectors=connectors, on_sentence=on_sentence, reserve_voice=reserve_voice, cancelled=cancelled)
        enqueue_extraction(room, event_id)

    # Commit the transcript and queued extraction before the reply model can fail.
    with store.turn(room_id) as room:
        _, current = room.details()
        return _finish_turn(room, model, turn, current, timings, transcript_saved=True, connectors=connectors, on_sentence=on_sentence, reserve_voice=reserve_voice, cancelled=cancelled)


def _finish_turn(room, model, turn, current, timings, *, transcript_saved=False, connectors=None, on_sentence=None, reserve_voice=None, cancelled=None):
    memory = {
        "participants": turn.context.participants,
        "standup": current,
        "recent_transcript": turn.history,
    }
    if turn.meeting and turn.meeting["mode"] == "transcribe":
        memory["existing_notes"] = room.notes()[-20:]
        facts = _facts("transcribe", turn.present, current, blocker_capture=transcript_saved)
        try:
            with room.note_transaction():
                Agent(model(), [MeetingNotes(room, turn.event_id)]).run(
                    turn.context, turn.text, json.dumps(memory, ensure_ascii=False),
                    system=lambda tools: room_prompt("transcribe", tools, facts),
                )
        except MODEL_FAILURES:
            logger.warning("Note extraction failed in room %s", turn.context.session)
        return room.snapshot()
    try:
        started = perf_counter()
        memory["open_blockers"] = room.open_blocker_titles()
        label = "facilitator" if turn.meeting else "open conversation, no meeting mode selected"
        facts = _facts(label, turn.present, current)
        registry = connectors(room, room.workspace_id()) if connectors else None
        standup = Standup(room, event_id=turn.event_id)
        note_saved = False
        held_after_note = False

        def confirm_note(context):
            nonlocal note_saved, held_after_note
            note_saved = True
            if turn.meeting and turn.meeting['mode'] == 'facilitator':
                held_after_note = standup.hold_for_update(context)

        skills = [MeetingNotes(room, turn.event_id, on_save=confirm_note), Scratchpad(room), standup]
        if any(person.get("kind") == "teammate" for person in turn.present):
            skills.append(Floor(room))
        provider = model()
        finish_speech = None
        if on_sentence is not None:
            def finish_speech(messages, tools):
                if held_after_note:
                    return "I’ve saved that."
                def reserve():
                    return reserve_voice is None or reserve_voice(room)
                if not reserve():
                    return ""
                return compose_meeting_speech(provider, messages, tools, on_sentence, reserve, cancelled)
        try:
            reply = Agent(provider, skills, connectors=registry).run(
                turn.context, turn.text, json.dumps(memory, ensure_ascii=False),
                system=lambda tools: room_prompt("facilitator", tools, facts), finish_speech=finish_speech,
            )
        except MODEL_FAILURES:
            if not note_saved:
                raise
            reply = "I’ve saved that."
        if held_after_note:
            reply = "I’ve saved that."
        if timings is not None:
            timings["tools_and_reply"] = perf_counter() - started
        line = spoken(reply)
        if line:
            append_reply(room, line)
    except MODEL_FAILURES as error:
        if transcript_saved:
            raise TurnProcessingError("Your update was recorded, but Sabha AI couldn’t finish its reply.") from error
        raise TurnProcessingError("Sabha AI couldn’t finish the reply. Try sending your update again.") from error
    return room.snapshot()


TEAMMATE_REASONS = {
    "standup": "Sabha AI is running the standup and it is your turn to give your update",
    "asked": "Sabha AI invited you to answer something someone asked you directly",
}


def record_teammate_turn(store, model, room_id, participant_id, event_id, *, timings=None, react=True):
    """Have a simulated teammate speak because it holds the floor, then let Sabha AI react. On a live call
    react=False records the line and leaves the reaction to the model on the call."""
    with store.connect() as db:
        room = store.room(db, room_id)
        participants, _ = room.details()
        person = next((item for item in participants
                       if item["id"] == participant_id and item.get("kind") == "teammate"), None)
        if person is None or participant_id not in room.present_ids():
            raise ParticipantNotFound("Teammate not found in this meeting.")
        if room.has_message(event_id):
            return room.snapshot()
        floor = room.floor()
        if not floor or floor["participant_id"] != participant_id:
            raise TeammateTurnNotOpen(f"It isn’t {person['name']}’s turn to speak.")
        workspace_id = room.workspace_id()
        if workspace_id and person.get("person_id"):
            records = persona_context(room, workspace_id, person["person_id"])
        else:
            records = {"person": {"name": person["name"], "role": person.get("role", "a teammate"), "manager": None},
                       "tickets": [], "blockers": [], "roster": []}
        transcript = room.history(limit=16)
    # The model call happens with no lock held, so nobody else is blocked while a teammate thinks.
    started = perf_counter()
    try:
        text = teammate_reply(model(), records["person"], records, transcript, TEAMMATE_REASONS[floor["reason"]])
    except (*MODEL_FAILURES, ValueError) as error:
        raise TurnProcessingError(f"{person['name']} couldn’t answer just now. Try again.") from error
    if timings is not None:
        timings["teammate"] = perf_counter() - started
    if not react:
        return record_line(store, room_id, participant_id, event_id, text, "teammate")
    return record_turn(store, model, room_id, participant_id, event_id, text, "teammate", timings=timings)
