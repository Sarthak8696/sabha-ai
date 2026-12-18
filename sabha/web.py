"""Local browser room for the standup and transcript demo."""

import asyncio
import logging
import os
import re
import wave
from collections.abc import Callable
from contextlib import asynccontextmanager, suppress
from functools import partial
from math import isfinite
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from typing import Literal
from urllib.error import HTTPError, URLError
from uuid import UUID

from fastapi import Cookie, Depends, FastAPI, HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from sabha.admin import ROOM_COOKIE, admin_routes, session_hash
from sabha.agent import Model
from sabha.followups import FollowupWorker, utc_now
from sabha.meeting import (InvalidTurn, ParticipantNotFound, TeammateTurnNotOpen, TurnProcessingError,
                           handle_silence, record_teammate_turn, record_turn, start_meeting)
from sabha.providers.chat import OpenAIModel, SarvamModel
from sabha.providers.speech import (MAX_AUDIO_BYTES, TRANSCRIPTION_PROMPT,
                                    ElevenLabsSpeech, OpenAIVoice, SarvamSpeech, SarvamTranscriber,
                                    transcribe_recording)
from sabha.providers.turn import MAX_PROBE_BYTES, end_of_turn, read_probe
from sabha.storage.control_plane import PostgresControlPlane
from sabha.storage.followups import delivered_followups
from sabha.storage.rooms import RoomNotFound, RoomStore
from sabha.voice_stream import LIVE_REPLY_TYPE, stream_room_reply


ASSETS = Path(__file__).with_name("web_assets")
AUDIO_TYPES = {"audio/webm": ".webm", "audio/mp4": ".mp4", "audio/ogg": ".ogg",
               "audio/wav": ".wav"}
logger = logging.getLogger(__name__)


class BrowserAssets(StaticFiles):
    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        response.headers["Cache-Control"] = "no-cache"
        return response


class SpeechStream(StreamingResponse):
    def __init__(self, audio, headers):
        super().__init__(iter(lambda: audio.read1(4096), b""), media_type="audio/mpeg", headers=headers)
        self.audio = audio

    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            self.audio.close()


def server_timing(durations):
    return ", ".join(f"{name};dur={seconds * 1000:.1f}" for name, seconds in durations.items())


class TeammateTurn(BaseModel):
    event_id: UUID


class ChatTurn(BaseModel):
    event_id: UUID
    participant_id: UUID
    text: str = Field(min_length=1, max_length=4000)


class MeetingStart(BaseModel):
    mode: Literal["facilitator", "transcribe"]
    present_ids: list[UUID] = Field(min_length=1)


class SilenceEvent(BaseModel):
    after_position: int = Field(ge=0)


def configured_model():
    provider = os.getenv("SABHA_AGENT_PROVIDER", "sarvam")
    if provider == "sarvam":
        if not os.getenv("SARVAM_API_KEY"):
            raise HTTPException(503, "Set SARVAM_API_KEY for the Sabha AI agent.")
        return SarvamModel(os.environ["SARVAM_API_KEY"], os.getenv("SARVAM_MODEL"))
    if provider == "openai":
        if not os.getenv("OPENAI_API_KEY"):
            raise HTTPException(503, "Set OPENAI_API_KEY for the Sabha AI agent.")
        return OpenAIModel(os.environ["OPENAI_API_KEY"], os.getenv("OPENAI_MODEL") or "gpt-4.1-mini")
    raise HTTPException(503, "Set SABHA_AGENT_PROVIDER to sarvam or openai.")


def configured_transcriber(recording):
    provider = os.getenv("SABHA_STT_PROVIDER", "sarvam")
    if provider == "sarvam":
        key = os.getenv("SARVAM_API_KEY")
        if not key:
            raise HTTPException(503, "Set SARVAM_API_KEY to use the microphone.")
        return SarvamTranscriber(key, os.getenv("SARVAM_STT_MODEL"), os.getenv("SARVAM_STT_LANGUAGE")).transcribe(recording)
    if provider == "openai":
        key = os.getenv("OPENAI_API_KEY")
        if not key:
            raise HTTPException(503, "Set OPENAI_API_KEY to use the microphone.")
        return OpenAIVoice(key).transcribe(recording, prompt=TRANSCRIPTION_PROMPT)
    raise HTTPException(503, "Set SABHA_STT_PROVIDER to sarvam or openai.")


# A premade ElevenLabs voice, which every account can use. Teammate voices are opt-in because
# the free plan does not allow library voices.
DEFAULT_ELEVENLABS_VOICE = "EXAVITQu4vr4xnSDxMaL"
VOICE_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")


def teammate_voice_ids(environ=None):
    """Voices for simulated teammates, from ELEVENLABS_TEAMMATE_VOICE_IDS="maya=ID,priya=ID"."""
    environ = os.environ if environ is None else environ
    voices = {}
    for pair in filter(None, (part.strip() for part in environ.get("ELEVENLABS_TEAMMATE_VOICE_IDS", "").split(","))):
        name, _, voice = (part.strip() for part in pair.partition("="))
        if not name or not VOICE_ID.fullmatch(voice):
            raise ValueError("Set ELEVENLABS_TEAMMATE_VOICE_IDS like maya=VOICE_ID,priya=VOICE_ID.")
        voices[name.casefold()] = voice
    return voices


# A teammate's voice is an opaque string handed to `speech`. "openai:<name>" means an OpenAI speech voice, which
# works whichever provider speaks for Sabha AI; anything else is an ElevenLabs voice id.
OPENAI_VOICE_PREFIX = "openai:"
OPENAI_VOICES = frozenset({"alloy", "ash", "ballad", "cedar", "coral", "echo", "fable", "marin", "nova", "onyx",
                           "sage", "shimmer", "verse"})
# Four different voices, none of them Sabha AI's own (ash for typed replies, marin on the live call).
OPENAI_TEAMMATE_VOICES = {"maya": "coral", "priya": "shimmer", "lee": "verse", "aarav": "echo"}


def openai_teammate_voices(environ):
    """The demo teammates' OpenAI voices, with OPENAI_TEAMMATE_VOICES="maya=sage,lee=onyx" changing any of them."""
    voices = dict(OPENAI_TEAMMATE_VOICES)
    for pair in filter(None, (part.strip() for part in environ.get("OPENAI_TEAMMATE_VOICES", "").split(","))):
        name, _, voice = (part.strip().casefold() for part in pair.partition("="))
        if not name or voice not in OPENAI_VOICES:
            raise ValueError("Set OPENAI_TEAMMATE_VOICES like maya=sage,lee=onyx, using OpenAI voices: "
                             + ", ".join(sorted(OPENAI_VOICES)) + ".")
        voices[name] = voice
    return {name: OPENAI_VOICE_PREFIX + voice for name, voice in voices.items()}


def configured_teammate_voices(environ=None):
    """Who speaks for the demo's simulated teammates: ElevenLabs when it speaks for Sabha AI too, else OpenAI
    whenever its key is set. SABHA_TEAMMATE_VOICES=off keeps them to captions."""
    environ = os.environ if environ is None else environ
    if environ.get("SABHA_TEAMMATE_VOICES", "").strip().lower() == "off":
        return {}
    if environ.get("SABHA_TTS_PROVIDER") == "elevenlabs":
        return teammate_voice_ids(environ)
    return openai_teammate_voices(environ) if environ.get("OPENAI_API_KEY") else {}


def configured_speech(text, voice=None):
    provider = os.getenv("SABHA_TTS_PROVIDER", "sarvam")
    if voice and voice.startswith(OPENAI_VOICE_PREFIX):
        if not (key := os.getenv("OPENAI_API_KEY")):
            raise HTTPException(503, "Set OPENAI_API_KEY for spoken replies.")
        return OpenAIVoice(key).open_audio(text, voice[len(OPENAI_VOICE_PREFIX):])
    if provider == "sarvam" and (key := os.getenv("SARVAM_API_KEY")):
        try:
            voice = SarvamSpeech.from_environment(key)
        except ValueError as error:
            raise HTTPException(503, str(error)) from None
        return voice.open_audio(text)
    if provider == "openai" and os.getenv("OPENAI_API_KEY"):
        return OpenAIVoice(os.environ["OPENAI_API_KEY"]).open_audio(text)
    if provider == "elevenlabs":
        if not (key := os.getenv("ELEVENLABS_API_KEY")):
            raise HTTPException(503, "Set ELEVENLABS_API_KEY for spoken replies.")
        voice = voice or os.getenv("ELEVENLABS_VOICE_ID") or DEFAULT_ELEVENLABS_VOICE
        return ElevenLabsSpeech(key, voice, os.getenv("ELEVENLABS_MODEL", "eleven_flash_v2_5")).open_audio(text)
    if provider == "sarvam":
        raise HTTPException(503, "Set SARVAM_API_KEY for spoken replies.")
    if provider == "openai":
        raise HTTPException(503, "Set OPENAI_API_KEY for spoken replies.")
    raise HTTPException(503, "Set SABHA_TTS_PROVIDER to sarvam, openai, or elevenlabs.")


def create_app(store=None, model: Callable[[], Model] = configured_model,
               transcribe=None, speech=configured_speech, score_turn=end_of_turn,
               control=None, allow_local_admin=None, *, followup_delay=None,
               followup_poll=1, followup_clock=utc_now, demo_access=None, reserve_voice=None,
               connectors=None, teammate_voices=None):
    if store is None:
        directory = Path(os.getenv("SABHA_DATA_DIR", ".sabha"))
        store = RoomStore(directory / "rooms.sqlite3", os.getenv("SABHA_ROOMS_DSN"))
    if demo_access is None and control is None and (dsn := os.getenv("SABHA_CONTROL_DSN")):
        control = PostgresControlPlane(dsn)
    if allow_local_admin is None:
        allow_local_admin = os.getenv("SABHA_ADMIN_LOCAL_HTTP") == "1"
    if teammate_voices is None:
        teammate_voices = teammate_voice_ids() if os.getenv("SABHA_TTS_PROVIDER") == "elevenlabs" else {}
    transcriber = configured_transcriber if transcribe is None else partial(transcribe_recording, transcribe)
    if followup_delay is None:
        followup_delay = float(os.getenv("SABHA_BLOCKER_FOLLOWUP_SECONDS", "0"))
    if not isfinite(followup_delay) or followup_delay < 0:
        raise ValueError("SABHA_BLOCKER_FOLLOWUP_SECONDS must be zero or a positive number of seconds")
    worker = FollowupWorker(store, model, followup_delay, followup_clock) if followup_delay else None
    enqueue_extraction = worker.enqueue if worker else None

    async def run_followups():
        while True:
            try:
                await asyncio.to_thread(worker.tick)
            except Exception as error:
                logger.warning("Follow-up worker tick failed (%s)", type(error).__name__)
            await asyncio.sleep(followup_poll)

    @asynccontextmanager
    async def lifespan(_):
        if not store.postgres_dsn:
            Path(store.sqlite_path).parent.mkdir(parents=True, exist_ok=True)
        store.initialize()
        task = asyncio.create_task(run_followups()) if worker else None
        try:
            yield
        finally:
            if task:
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task

    schema = {} if demo_access is None else {"docs_url": None, "redoc_url": None, "openapi_url": None}
    app = FastAPI(title="Sabha AI Room", lifespan=lifespan, **schema)
    app.mount("/assets", BrowserAssets(directory=ASSETS), name="assets")
    if demo_access is None:
        app.include_router(admin_routes(control, store, allow_local_http=allow_local_admin))

    def room_access(room_id: UUID, request: Request, code: str | None = Cookie(default=None, alias=ROOM_COOKIE)):
        workspace_id = store.room_workspace(str(room_id))
        if demo_access is not None:
            demo_access(request, str(room_id), workspace_id)
            return workspace_id
        if workspace_id is not None:
            if control is None or not code or len(code) != 43:
                raise RoomNotFound(room_id)
            with control.connect() as connection:
                if not control.admin_account(connection, session_hash(code), UUID(workspace_id)):
                    raise RoomNotFound(room_id)
        return workspace_id

    scoped_room = [Depends(room_access)]

    def room_response(snapshot):
        voiced = [person["id"] for person in snapshot["participants"]
                  if person.get("kind") == "teammate" and person["name"].casefold() in teammate_voices]
        return {**snapshot, "followups_enabled": worker is not None, "voiced_participants": voiced}

    def stream_turn(room_id, participant_id, event_id, text, source, timings=None):
        timings = timings if timings is not None else {}

        def process(emit, cancelled):
            started = perf_counter()
            try:
                snapshot = record_turn(store, model, room_id, participant_id, event_id, text, source,
                                       timings=timings, enqueue_extraction=enqueue_extraction, on_sentence=emit,
                                       reserve_voice=reserve_voice, cancelled=cancelled, connectors=connectors)
            except InvalidTurn as error:
                raise HTTPException(422, str(error)) from error
            except ParticipantNotFound as error:
                raise HTTPException(404, str(error)) from error
            except TurnProcessingError as error:
                raise HTTPException(502, str(error)) from error
            timings["meeting"] = perf_counter() - started
            return {"room": room_response(snapshot), "server_timing": server_timing(timings)}

        return stream_room_reply(process, speech, initial=text.strip())

    @app.exception_handler(RoomNotFound)
    async def room_not_found(_, __):
        return JSONResponse({"detail": "Room not found."}, status_code=404)

    @app.exception_handler(InvalidTurn)
    @app.exception_handler(ParticipantNotFound)
    @app.exception_handler(TurnProcessingError)
    async def meeting_error(_, error):
        statuses = {TeammateTurnNotOpen: 409, InvalidTurn: 422, ParticipantNotFound: 404, TurnProcessingError: 502}
        status = next(code for kind, code in statuses.items() if isinstance(error, kind))
        return JSONResponse({"detail": str(error)}, status_code=status)

    @app.get("/")
    def index():
        return FileResponse(ASSETS / "index.html", headers={"Cache-Control": "no-cache"})

    @app.post("/api/rooms", status_code=201)
    def create_room():
        if demo_access is not None:
            raise RoomNotFound
        room_id = store.create()
        with store.connect() as db:
            return room_response(store.room(db, room_id).snapshot())

    @app.get("/api/rooms/{room_id}")
    def get_room(room_id: UUID, response: Response, workspace_id: str | None = Depends(room_access)):
        response.headers["Cache-Control"] = "no-store"
        if workspace_id:
            return room_response(store.workspace_meeting(workspace_id, str(room_id)))
        with store.connect() as db:
            return room_response(store.room(db, str(room_id)).snapshot())

    @app.get("/api/rooms/{room_id}/followups", dependencies=scoped_room)
    def get_followups(room_id: UUID, response: Response):
        response.headers["Cache-Control"] = "no-store"
        with store.connect() as db:
            room = store.room(db, str(room_id))
            return {"followups": delivered_followups(room), "notes": room.notes()}

    @app.post("/api/rooms/{room_id}/messages", dependencies=scoped_room)
    def post_message(room_id: UUID, turn: ChatTurn, request: Request):
        if request.headers.get("Accept") == LIVE_REPLY_TYPE:
            return stream_turn(str(room_id), str(turn.participant_id), str(turn.event_id), turn.text, "chat")
        return room_response(record_turn(store, model, str(room_id), str(turn.participant_id),
                                         str(turn.event_id), turn.text, "chat", enqueue_extraction=enqueue_extraction,
                                         connectors=connectors))

    @app.post("/api/rooms/{room_id}/teammates/{participant_id}/turn", dependencies=scoped_room)
    def teammate_turn(room_id: UUID, participant_id: UUID, turn: TeammateTurn):
        return room_response(record_teammate_turn(store, model, str(room_id), str(participant_id),
                                                  str(turn.event_id)))

    @app.post("/api/rooms/{room_id}/start", dependencies=scoped_room)
    def start(room_id: UUID, request: MeetingStart):
        present_ids = list(dict.fromkeys(map(str, request.present_ids)))
        return room_response(start_meeting(store, model, str(room_id), request.mode, present_ids))

    @app.post("/api/rooms/{room_id}/silence", dependencies=scoped_room)
    def silence(room_id: UUID, event: SilenceEvent):
        return room_response(handle_silence(store, model, str(room_id), event.after_position))

    @app.post("/api/voice/end-of-turn")
    async def detect_end_of_turn(request: Request):
        if request.headers.get("content-type") != "audio/wav":
            raise HTTPException(415, "Expected WAV audio.")
        probe = bytearray()
        async for chunk in request.stream():
            if len(probe) + len(chunk) > MAX_PROBE_BYTES:
                raise HTTPException(413, "Turn detection accepts up to eight seconds of audio.")
            probe.extend(chunk)
        try:
            samples = read_probe(probe)
        except (wave.Error, EOFError) as error:
            raise HTTPException(422, "Turn detection needs 16 kHz mono WAV audio.") from error
        try:
            complete = await run_in_threadpool(score_turn, samples)
        except Exception as error:
            logger.warning("Smart Turn unavailable (%s)", type(error).__name__)
            raise HTTPException(503, "Smart Turn is unavailable. Using five-second pauses.") from error
        return {"complete": complete}

    @app.get("/api/rooms/{room_id}/messages/{event_id}/speech", dependencies=scoped_room)
    def get_speech(room_id: UUID, event_id: UUID):
        with store.connect() as db:
            line = store.room(db, str(room_id)).spoken_line(str(event_id))
        if line is None:
            raise HTTPException(404, "Sabha AI reply not found in this room.")
        voice = None
        if line["source"] == "teammate":
            if (voice := teammate_voices.get(line["speaker"].casefold())) is None:
                raise HTTPException(404, f"{line['speaker']} has no voice configured.")
        try:
            started = perf_counter()
            audio = speech(line["body"][:3500], voice) if voice else speech(line["body"][:3500])
        except HTTPError as error:
            status = error.code
            error.close()
            if status in (401, 403):
                detail = "Speech provider rejected the API credentials. Check the server’s speech API key."
            elif status == 429:
                detail = "Speech provider rate limit reached. Try playing the reply again shortly."
            elif status in (400, 404, 422):
                detail = "Speech provider rejected the voice settings. Check the selected speaker and language."
            else:
                detail = "Speech provider could not generate this reply. Try again."
            raise HTTPException(502, detail) from None
        except (URLError, TimeoutError) as error:
            raise HTTPException(502, "Sabha AI’s voice provider could not generate this reply.") from error
        return SpeechStream(audio, {
            "Cache-Control": "private, no-store",
            "Server-Timing": server_timing({"tts_headers": perf_counter() - started}),
        })

    @app.post("/api/rooms/{room_id}/audio", dependencies=scoped_room)
    async def post_audio(room_id: UUID, participant_id: UUID, event_id: UUID, request: Request, response: Response):
        media_type = request.headers.get("content-type", "").split(";", 1)[0].lower()
        suffix = AUDIO_TYPES.get(media_type)
        if suffix is None:
            raise HTTPException(415, "Unsupported microphone recording format.")
        with store.connect() as db:
            room = store.room(db, str(room_id))
            participants, _ = room.details()
            meeting = room.meeting_mode()
            present_ids = set(meeting["present_ids"]) if meeting else {person["id"] for person in participants}
            if str(participant_id) not in present_ids:
                raise HTTPException(404, "Participant not found in this room.")
            if room.has_message(str(event_id)):
                return room_response(room.snapshot())
        with TemporaryDirectory(prefix="sabha-room-") as directory:
            path = Path(directory) / f"update{suffix}"
            size = 0
            with path.open("wb") as output:
                async for chunk in request.stream():
                    size += len(chunk)
                    if size > MAX_AUDIO_BYTES and suffix != ".wav":
                        raise HTTPException(413, "Use WAV for a recording over 4 MiB.")
                    output.write(chunk)
            if not size:
                raise HTTPException(422, "The recording is empty.")
            try:
                started = perf_counter()
                text = await run_in_threadpool(transcriber, path)
            except (wave.Error, EOFError) as error:
                raise HTTPException(422, "This audio file is not a readable WAV recording.") from error
            except (URLError, TimeoutError) as error:
                raise HTTPException(502, "Transcription failed. Try recording again or type your update.") from error
            timings = {"transcribe": perf_counter() - started}
        if request.headers.get("Accept") == LIVE_REPLY_TYPE:
            return stream_turn(str(room_id), str(participant_id), str(event_id), text, "microphone", timings)
        started = perf_counter()
        snapshot = await run_in_threadpool(record_turn, store, model, str(room_id), str(participant_id),
                                           str(event_id), text, "microphone", timings=timings,
                                           enqueue_extraction=enqueue_extraction, connectors=connectors)
        timings["meeting"] = perf_counter() - started
        response.headers["Server-Timing"] = server_timing(timings)
        return room_response(snapshot)

    return app


app = create_app()
