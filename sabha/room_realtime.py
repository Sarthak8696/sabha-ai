"""Live voice for the demo meeting room: Sabha AI runs the standup by voice.

The browser talks to a speech-to-speech model directly. That model is the facilitator, and it runs the
standup by calling the same tools the text room gives its facilitator (standup updates, notes, the floor,
tracker tickets). The browser carries each call to this server, which runs it against the room's own state,
so the standup, the notes and the tickets are the room's, not a copy. Everything said is recorded here as
it is heard, which is what keeps the transcript, the notes panel and "who spoke last" truthful.

The simulated teammates are not on the call. Their lines are written here, one model call each, recorded,
and handed to the facilitator as text. A call can do nothing in the room until it has started, and what its
browser may send is capped, so the HTTP endpoints cannot be used as an open door.
"""

import json
import logging
from contextlib import contextmanager
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request as HttpRequest
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, ConfigDict, Field

from sabha import realtime_voice
from sabha.agent import Agent, Context
from sabha.demo_budget import reserve_run_units
from sabha.demo_voice import _reserve_provider_starts
from sabha.meeting import (InvalidTurn, ParticipantNotFound, TeammateTurnNotOpen, TurnProcessingError, live_opening,
                           live_silence, record_agent_line, record_line, record_teammate_turn, room_facts)
from sabha.prompts import SILENT, room_prompt
from sabha.realtime_voice import build_session
from sabha.skills.floor import Floor
from sabha.skills.notes import MeetingNotes, Scratchpad
from sabha.skills.standup import Standup

logger = logging.getLogger(__name__)

MAX_LINES = 150        # what people, teammates and Sabha AI may say, and quiet-room checks, in one call
MAX_TOOL_CALLS = 60

STYLE = """The call
- You are on a live voice call. {name} is on the microphone. Everyone else in the meeting is a simulated teammate: what they say reaches you as text in the form "Name: what they said", and you treat it as something they just said aloud. A line that begins with a label such as meeting_started: or quiet_timeout: describes something that happened in the meeting. Act on it.
- Speak in one or two short sentences, the way you would on a call. When there is nothing for you to say, say nothing at all. Never say the word silent.
- Hear a person's whole update before you record it with standup_update, and record it as soon as they finish.
- Say people's names and ticket keys naturally, and never read out internal IDs.
- If {name} interrupts you, stop and listen."""

BLOCKED = ("Sabha AI doesn’t act in a tracker because of something a teammate said. "
           "Ask the person on the call to say it themselves.")


def live_instructions(tools, facts, person):
    """The text-room facilitator's own prompt, adapted for speech: nobody writes a silence marker aloud."""
    prompt = room_prompt("facilitator", tools, facts)
    prompt = prompt.replace(f"Reply with exactly {SILENT}", "Say nothing at all")
    prompt = prompt.replace(f"reply {SILENT}", "say nothing").replace(SILENT, "silence")
    return prompt + "\n\n" + STYLE.format(name=person["name"])


class Line(BaseModel):
    model_config = ConfigDict(extra="forbid")
    participant_id: UUID | None = None
    event_id: UUID
    text: str
    source: Literal["microphone", "chat", "agent"]


class Open(BaseModel):
    model_config = ConfigDict(extra="forbid")
    present_ids: list[UUID] = Field(default_factory=list, max_length=12)


class Silence(BaseModel):
    model_config = ConfigDict(extra="forbid")
    after_position: int = Field(ge=0)


class TeammateLine(BaseModel):
    model_config = ConfigDict(extra="forbid")
    event_id: UUID


class ToolCall(BaseModel):
    model_config = ConfigDict(extra="forbid")
    arguments: dict


@contextmanager
def _http_errors():
    try:
        yield
    except TeammateTurnNotOpen as error:
        raise HTTPException(409, str(error)) from error
    except InvalidTurn as error:
        raise HTTPException(422, str(error)) from error
    except ParticipantNotFound as error:
        raise HTTPException(404, str(error)) from error
    except TurnProcessingError as error:
        raise HTTPException(502, str(error)) from error


def _agent(room, connectors, *, event_id=None, teammate_spoke=False):
    """The room facilitator's tools, as the text room builds them for a turn. Only their definitions and their
    run functions are used: the model on the call, not an agent loop here, decides what to call."""
    participants, _ = room.details()
    present = room.present_ids()
    standup = Standup(room, event_id=event_id)
    skills = [MeetingNotes(room, event_id or "", on_save=standup.hold_for_update), Scratchpad(room), standup]
    if any(person.get("kind") == "teammate" and person["id"] in present for person in participants):
        skills.append(Floor(room))
    workspace_id = room.workspace_id()
    registry = connectors(room, workspace_id) if connectors and workspace_id and not teammate_spoke else None
    return Agent(None, skills, connectors=registry)


def room_realtime_routes(store, starter, *, enabled, disabled_reason, rooms_for_demo, model, connectors, run_limit):
    router = APIRouter()
    settings = starter.settings if starter else None

    def rooms(demo_id):
        if not enabled:
            raise HTTPException(503, disabled_reason)
        return rooms_for_demo(demo_id)

    def use(room, session_room, counter=None, cap=0):
        """The room's live call, if there is one that has not run out. Counts what the browser sends during it."""
        table = store.table("demo_realtime_calls")
        row = room.execute(f"SELECT id, tools, lines FROM {table} WHERE room_id = ? AND kind = 'room' "
                           "AND expires_at > ? ORDER BY expires_at DESC LIMIT 1",
                           (session_room, realtime_voice.now())).fetchone()
        if row is None:
            raise HTTPException(409, "Start the live call first.")
        if counter:
            if row[{"tools": 1, "lines": 2}[counter]] >= cap:
                raise HTTPException(429, "This live call has reached its limit. End it and start another.")
            room.execute(f"UPDATE {table} SET {counter} = {counter} + 1 WHERE room_id = ? AND id = ?",
                         (session_room, row[0]))

    def build(live_room, participant_id):
        with store.connect() as db:
            room = store.room(db, live_room)
            participants, _ = room.details()
            person = next((item for item in participants
                           if item["id"] == participant_id and item.get("kind") != "teammate"), None)
            if person is None:
                raise HTTPException(404, "Join the meeting before starting a call.")
            meeting = room.meeting_mode()
            if meeting and meeting["mode"] != "facilitator":
                raise HTTPException(409, "Sabha AI stays silent in transcription mode, so there is no call to join.")
            if meeting and participant_id not in meeting["present_ids"]:
                raise HTTPException(404, "You were not marked present for this meeting.")
            tools = list(_agent(room, connectors).tools.values())
            return build_session(settings, live_instructions(tools, room_facts(room), person), tools)

    @router.post("/api/demos/{demo_id}/room-live")
    async def start_call(demo_id: UUID, participant_id: UUID, request: HttpRequest):
        session_room, live_room = await run_in_threadpool(rooms, str(demo_id))
        session = await run_in_threadpool(build, live_room, str(participant_id))
        return await starter.start(request, str(demo_id), session_room, session, kind="room",
                                   seconds=settings.room_seconds)

    @router.post("/api/demos/{demo_id}/room-live/open")
    def open_meeting(demo_id: UUID, body: Open):
        session_room, live_room = rooms(str(demo_id))
        with store.turn(live_room) as room:
            use(room, session_room)
            everyone = [person["id"] for person in room.details()[0]]
        present = [str(item) for item in dict.fromkeys(body.present_ids)] or everyone
        with _http_errors():
            return {"event": live_opening(store, live_room, present)}

    @router.post("/api/demos/{demo_id}/room-live/lines")
    def add_line(demo_id: UUID, line: Line):
        if (line.source == "agent") != (line.participant_id is None):
            raise HTTPException(422, "Sabha AI’s lines have no participant, and everyone else’s have one.")
        session_room, live_room = rooms(str(demo_id))
        with store.turn(live_room) as room:
            use(room, session_room, "lines", MAX_LINES)
        with _http_errors():
            if line.source == "agent":
                record_agent_line(store, live_room, str(line.event_id), line.text)
            else:
                record_line(store, live_room, str(line.participant_id), str(line.event_id), line.text, line.source)
        return {"recorded": True}

    @router.post("/api/demos/{demo_id}/room-live/tools/{tool_name}")
    def run_tool(demo_id: UUID, tool_name: str, call: ToolCall):
        session_room, live_room = rooms(str(demo_id))
        with store.turn(live_room) as room:
            use(room, session_room, "tools", MAX_TOOL_CALLS)
            last = room.last_utterance()
            if last is None:
                return {"result": {"error": "Nobody has spoken yet."}}
            participants, _ = room.details()
            teammate = any(person["id"] == last["participant_id"] and person.get("kind") == "teammate"
                           for person in participants)
            agent = _agent(room, connectors, event_id=last["id"], teammate_spoke=teammate)
            tool = agent.tools.get(tool_name)
            if tool is None:
                everything = _agent(room, connectors, event_id=last["id"]).tools
                if teammate and tool_name in everything:
                    return {"result": {"error": BLOCKED}}
                raise HTTPException(404, "Unknown meeting tool.")
            present = room.present_ids()
            context = Context(live_room, last["speaker"],
                              tuple(person["name"] for person in participants if person["id"] in present),
                              event_id=last["id"], utterance=last["body"])
            try:
                result = tool.run(context, **call.arguments)
            except (KeyError, TypeError, ValueError, AttributeError, RuntimeError, OSError):
                result = {"error": "Tool call failed. Check arguments or connector configuration."}
        return {"result": json.loads(json.dumps(result, ensure_ascii=False, default=str))}

    @router.post("/api/demos/{demo_id}/room-live/teammates/{participant_id}/line")
    def teammate_line(demo_id: UUID, participant_id: UUID, turn: TeammateLine):
        session_room, live_room = rooms(str(demo_id))
        with store.turn(live_room) as room:
            use(room, session_room, "lines", MAX_LINES)
            if run_limit is not None:
                reserve_run_units(room, str(demo_id), 1, run_limit)
            _reserve_provider_starts(room, starter.daily_limit, 1)
        with _http_errors():
            record_teammate_turn(store, model, live_room, str(participant_id), str(turn.event_id), react=False)
        return {"event_id": str(turn.event_id)}

    @router.post("/api/demos/{demo_id}/room-live/silence")
    def quiet_room(demo_id: UUID, event: Silence):
        session_room, live_room = rooms(str(demo_id))
        with store.turn(live_room) as room:
            use(room, session_room, "lines", MAX_LINES)
        return {"event": live_silence(store, live_room, event.after_position)}

    return router
