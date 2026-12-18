"""Realtime voice for the demo: Ask Sabha AI, and the meeting room (see room_realtime.py).

The browser talks to a speech-to-speech model directly over WebRTC. This server does the handshake,
so the API key never leaves it and the HTTP endpoint takes no model, instructions or tools from the caller.
(The browser still owns the data channel, so a visitor with developer tools can send session updates.)
It runs the read-only workspace tools the model asks for, and caps how many sessions a run or a day can start.
"""

import asyncio
import hashlib
import http.client
import json
import logging
import os
import re
import time
from contextlib import suppress
from dataclasses import dataclass
from urllib.error import URLError
from urllib.request import Request, urlopen
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, Request as HttpRequest, Response
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, ConfigDict

from sabha.agent import ROLE
from sabha.demo_answers import INSTRUCTIONS, WorkspaceRecords
from sabha.demo_voice import _reserve_provider_starts

logger = logging.getLogger(__name__)

REALTIME_CALLS_URL = "https://api.openai.com/v1/realtime/calls"
DEFAULT_MODEL = "gpt-realtime-2.1"
DEFAULT_VOICE = "marin"
DEFAULT_SECONDS = 120
DEFAULT_ROOM_SECONDS = 300  # a standup takes longer than a question
DEFAULT_DAILY_UNITS = 300   # the day's allowance when SABHA_DEMO_VOICE_DAILY_LIMIT is not set: 30 sessions
TRANSCRIPTION_MODEL = "gpt-4o-mini-transcribe"
# How loud speech must be before the provider counts it, from 0 to 1. Its default of 0.5 lets a small noise cut
# Sabha off mid-sentence, so the call asks for more, and a pause has to last a little longer to end a turn.
DEFAULT_VAD_THRESHOLD = 0.7
VAD_SILENCE_MS = 700
UNIT_SECONDS = 12           # a session uses one daily provider unit per twelve seconds it may run: ten per two minutes
HANGUP_GRACE_SECONDS = 15   # how long past its time a session may run before the server hangs up
MAX_OFFER_BYTES = 32_768
MAX_ANSWER_BYTES = 65_536
OFF = "Realtime voice is off for this demo."
SWITCHED_OFF = {"0", "false", "off", "no"}
SOURCE_FIELDS = ("id", "key", "title", "url", "speaker", "room_id", "event_id")
CATEGORIES = {"all", "tickets", "blockers", "people", "updates", "followups"}
NAME = re.compile(r"[A-Za-z0-9._:-]{1,64}")
CALL_ID = re.compile(r"[A-Za-z0-9_-]{1,128}")
LIMIT_RUN = {"X-Sabha-Limit": "run"}

STYLE = """
You are speaking aloud in a live voice conversation. Keep every reply to one to three short spoken
sentences. State a workspace fact only after a tool call in this turn returned it; otherwise say you
can't confirm it from this workspace's records. Say ticket keys such as REL-218 naturally and never
read out internal IDs. Do not use lists, headings or markdown. If the user interrupts, stop and
answer the new question.
"""


@dataclass(frozen=True)
class RealtimeSettings:
    model: str
    voice: str
    seconds: int
    room_seconds: int
    sessions_per_run: int | None   # None: a run may start as many sessions as it likes; the day's units still apply
    vad_threshold: float = DEFAULT_VAD_THRESHOLD


def _whole_number(environ, name, default, low, high):
    value = environ.get(name)
    if value is None:
        return default
    try:
        number = int(value)
    except ValueError:
        number = low - 1
    if not low <= number <= high:
        raise ValueError(f"Set {name} to a whole number from {low} to {high}.")
    return number


def _threshold(environ, name, default):
    value = environ.get(name)
    if value is None:
        return default
    try:
        number = float(value)
    except ValueError:
        number = 0.0
    if not 0 < number < 1:   # also refuses nan, which compares false to everything
        raise ValueError(f"Set {name} to a number above 0 and below 1, such as {default}.")
    return number


def _name(environ, variable, default):
    value = environ.get(variable, default)
    if not NAME.fullmatch(value):
        raise ValueError(f"Set {variable} to a model or voice name such as {default}.")
    return value


def realtime_settings(environ=None):
    environ = os.environ if environ is None else environ
    return RealtimeSettings(
        model=_name(environ, "SABHA_REALTIME_MODEL", DEFAULT_MODEL),
        voice=_name(environ, "SABHA_REALTIME_VOICE", DEFAULT_VOICE),
        seconds=_whole_number(environ, "SABHA_REALTIME_SESSION_SECONDS", DEFAULT_SECONDS, 1, 600),
        room_seconds=_whole_number(environ, "SABHA_REALTIME_ROOM_SECONDS", DEFAULT_ROOM_SECONDS, 1, 900),
        sessions_per_run=_whole_number(environ, "SABHA_REALTIME_SESSIONS_PER_RUN", None, 1, 20),
        vad_threshold=_threshold(environ, "SABHA_REALTIME_VAD_THRESHOLD", DEFAULT_VAD_THRESHOLD),
    )


def realtime_availability(enabled=None, environ=None):
    """Whether realtime voice is on, and if not, why. It is on whenever OPENAI_API_KEY is set, unless
    SABHA_DEMO_REALTIME switches it off. `enabled` overrides the environment."""
    environ = os.environ if environ is None else environ
    if enabled is None:
        if environ.get("SABHA_DEMO_REALTIME", "").strip().lower() in SWITCHED_OFF:
            return False, OFF
        if not environ.get("OPENAI_API_KEY"):
            return False, "Set OPENAI_API_KEY in the server environment, then restart Sabha AI."
        return True, None
    return (True, None) if enabled else (False, OFF)


def now():
    return int(time.time())


def session_units(seconds):
    return max(1, -(-seconds // UNIT_SECONDS))


def build_session(settings, instructions, tools):
    """The session the provider runs. Only the server builds it, so the HTTP endpoint takes nothing from the caller."""
    return {
        "type": "realtime",
        "model": settings.model,
        "instructions": instructions,
        "tools": [{"type": "function", **tool.definition()["function"]} for tool in tools],
        "tool_choice": "auto",
        "audio": {
            "input": {
                "transcription": {"model": TRANSCRIPTION_MODEL},
                "turn_detection": {"type": "server_vad", "threshold": settings.vad_threshold, "prefix_padding_ms": 300,
                                   "silence_duration_ms": VAD_SILENCE_MS, "create_response": True,
                                   "interrupt_response": True},
            },
            "output": {"voice": settings.voice},
        },
    }


def realtime_session(settings):
    return build_session(settings, ROLE + "\n" + INSTRUCTIONS + STYLE, WorkspaceRecords(lambda: None).tools())


def _multipart(boundary, parts):
    body = []
    for name, content_type, value in parts:
        headers = f'Content-Disposition: form-data; name="{name}"'
        if content_type:
            headers += f"\r\nContent-Type: {content_type}"
        body.append(f"--{boundary}\r\n{headers}\r\n\r\n{value}\r\n")
    body.append(f"--{boundary}--\r\n")
    return "".join(body).encode()


def openai_call(key, timeout=20):
    """Forward a browser's WebRTC offer to OpenAI. Returns the answer SDP and the call id, if one came back."""
    def open_call(sdp, session, identity):
        boundary = "sabha-" + uuid4().hex
        body = _multipart(boundary, [("sdp", None, sdp), ("session", "application/json", json.dumps(session))])
        request = Request(REALTIME_CALLS_URL, data=body, method="POST", headers={
            "Authorization": f"Bearer {key}", "Accept": "application/sdp",
            "Content-Type": f"multipart/form-data; boundary={boundary}", "OpenAI-Safety-Identifier": identity,
        })
        with urlopen(request, timeout=timeout) as response:
            answer = response.read(MAX_ANSWER_BYTES).decode("utf-8")
            location = response.headers.get("Location") or ""
        call_id = location.rstrip("/").rsplit("/", 1)[-1]
        return answer, call_id if CALL_ID.fullmatch(call_id) else None
    return open_call


def openai_hangup(key, timeout=10):
    def hang_up(call_id):
        request = Request(f"{REALTIME_CALLS_URL}/{call_id}/hangup", data=b"", method="POST",
                          headers={"Authorization": f"Bearer {key}"})
        urlopen(request, timeout=timeout).close()
    return hang_up


def initialize_realtime(store):
    with store.connect() as db:
        # tools and lines count what the browser has sent during a call, so a call cannot be used without limit.
        db.execute(f"""CREATE TABLE IF NOT EXISTS {store.table('demo_realtime_calls')} (
            room_id TEXT NOT NULL REFERENCES {store.table('rooms')}(id) ON DELETE CASCADE,
            id TEXT NOT NULL, kind TEXT NOT NULL, expires_at INTEGER NOT NULL,
            tools INTEGER NOT NULL DEFAULT 0, lines INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (room_id, id)
        )""")


def _reserve_session(store, room_id, daily_limit, sessions_per_run, kind, seconds):
    table = store.table("demo_realtime_calls")
    with store.turn(room_id) as room:
        count, = room.execute(f"SELECT COUNT(*) FROM {table} WHERE room_id = ?", (room_id,)).fetchone()
        if sessions_per_run is not None and count >= sessions_per_run:
            raise HTTPException(429, f"This demo run has used all {sessions_per_run} of its realtime voice sessions.",
                                headers=LIMIT_RUN)
        _reserve_provider_starts(room, daily_limit, session_units(seconds))
        session_id = str(uuid4())
        room.execute(f"INSERT INTO {table} (room_id, id, kind, expires_at) VALUES (?, ?, ?, ?)",
                     (room_id, session_id, kind, now() + seconds + HANGUP_GRACE_SECONDS))
        return session_id


def _release_session(store, room_id, session_id):
    """Give the run its session back after a failed start. The day's units stay spent, which errs on the safe side."""
    with store.turn(room_id) as room:
        room.execute(f"DELETE FROM {store.table('demo_realtime_calls')} WHERE room_id = ? AND id = ?",
                     (room_id, session_id))


class SessionStarter:
    """Starts calls for Ask and for the meeting room: validates the browser's offer, spends the run's and the
    day's allowance, forwards the offer, and hangs up on its own if the browser never does."""

    def __init__(self, store, *, settings, daily_limit, open_call, hang_up):
        self.store = store
        self.settings = settings
        self.open_call = open_call
        self.hang_up = hang_up
        self.daily_limit = DEFAULT_DAILY_UNITS if daily_limit is None else daily_limit   # paid audio never runs without one
        self.background = set()

    async def _end_session(self, call_id):
        try:
            await run_in_threadpool(self.hang_up, call_id)
        except Exception as error:
            logger.warning("Realtime hang-up failed (%s)", type(error).__name__)

    def _hang_up_later(self, call_id, seconds):
        loop = asyncio.get_running_loop()

        def fire():
            task = loop.create_task(self._end_session(call_id))
            self.background.add(task)
            task.add_done_callback(self.background.discard)

        loop.call_later(seconds + HANGUP_GRACE_SECONDS, fire)

    async def start(self, request, run_id, room_id, session, *, kind, seconds):
        if request.headers.get("content-type", "").split(";", 1)[0].strip().lower() != "application/sdp":
            raise HTTPException(415, "Expected a WebRTC offer.")
        offer = bytearray()
        async for chunk in request.stream():
            if len(offer) + len(chunk) > MAX_OFFER_BYTES:
                raise HTTPException(413, "This offer is too large.")
            offer.extend(chunk)
        try:
            sdp = offer.decode("utf-8")
        except UnicodeDecodeError:
            sdp = ""
        if not sdp.startswith("v=0") or "m=audio" not in sdp:
            raise HTTPException(422, "Expected a WebRTC offer with audio.")
        session_id = await run_in_threadpool(_reserve_session, self.store, room_id, self.daily_limit,
                                             self.settings.sessions_per_run, kind, seconds)
        identity = hashlib.sha256(f"sabha-demo-run:{run_id}".encode()).hexdigest()[:32]
        try:
            answer, call_id = await run_in_threadpool(self.open_call, sdp, session, identity)
        except (OSError, ValueError, http.client.HTTPException) as error:
            logger.warning("Realtime call failed (%s)", type(error).__name__)
            close = getattr(error, "close", None)
            if close:
                with suppress(Exception):
                    close()
            await run_in_threadpool(_release_session, self.store, room_id, session_id)
            raise HTTPException(502, "Realtime voice couldn’t start. Try again, or use the microphone button.") from None
        if call_id:
            self._hang_up_later(call_id, seconds)
        return Response(answer, media_type="application/sdp", headers={
            "Cache-Control": "no-store", "X-Sabha-Realtime-Session": session_id,
            "X-Sabha-Realtime-Seconds": str(seconds),
        })


def _checked(name, arguments):
    """Refuse anything the workspace tools do not document, before it reaches them."""
    def refuse(reason):
        raise HTTPException(422, f"Check the {name} arguments: {reason}.")

    if name == "search_workspace":
        if "query" not in arguments or set(arguments) - {"query", "category"}:
            refuse("expected query and optionally category")
        if not isinstance(arguments["query"], str) or len(arguments["query"]) > 200:
            refuse("query must be text of up to 200 characters")
        category = arguments.get("category", "all")
        if not isinstance(category, str) or category not in CATEGORIES:
            refuse("unknown category")
    else:
        ids = arguments.get("ids")
        if set(arguments) != {"ids"} or not isinstance(ids, list) or len(ids) > 6 \
                or not all(isinstance(item, str) and len(item) <= 200 for item in ids):
            refuse("expected up to six record IDs")
    return arguments


class ToolCall(BaseModel):
    model_config = ConfigDict(extra="forbid")
    arguments: dict


def realtime_routes(store, starter, *, enabled, disabled_reason, room_for_demo, read_state):
    router = APIRouter()
    settings = starter.settings if starter else None

    def run_room(demo_id):
        if not enabled:
            raise HTTPException(503, disabled_reason)
        return room_for_demo(demo_id)

    @router.get("/api/demo/realtime")
    def realtime_status(response: Response):
        response.headers["Cache-Control"] = "no-store"
        if enabled:
            return {"available": True, "seconds": settings.seconds, "room_seconds": settings.room_seconds}
        return {"available": False, "detail": disabled_reason}

    @router.post("/api/demos/{demo_id}/realtime")
    async def start_session(demo_id: UUID, request: HttpRequest):
        room_id = await run_in_threadpool(run_room, str(demo_id))
        return await starter.start(request, str(demo_id), room_id, realtime_session(settings),
                                   kind="ask", seconds=settings.seconds)

    @router.post("/api/demos/{demo_id}/realtime/tools/{tool_name}")
    def run_tool(demo_id: UUID, tool_name: str, call: ToolCall):
        run_room(str(demo_id))
        records = WorkspaceRecords(lambda: read_state(str(demo_id)))
        tool = {item.name: item for item in records.tools()}.get(tool_name)
        if tool is None:
            raise HTTPException(404, "Unknown workspace tool.")
        arguments = _checked(tool_name, call.arguments)
        try:
            result = tool.run(None, **arguments)
        except (TypeError, ValueError):
            raise HTTPException(422, f"Check the {tool_name} arguments.") from None
        sources = [{field: citation[field] for field in SOURCE_FIELDS if field in citation}
                   for citation in list(records.cited.values())[:6]]
        return {"result": result, "sources": sources}

    return router
