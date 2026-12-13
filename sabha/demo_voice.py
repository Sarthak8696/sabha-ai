"""Read-only voice questions about a single competition demo run."""

import logging
import os
import wave
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from urllib.error import HTTPError, URLError
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field

from sabha.demo_answers import UNKNOWN_ANSWER, render_answer, select_facts
from sabha.providers.turn import MAX_PROBE_BYTES, SAMPLE_RATE, read_probe
from sabha.web import SpeechStream, server_timing


MAX_QUESTION_SECONDS = 30
MAX_QUESTION_BYTES = SAMPLE_RATE * MAX_QUESTION_SECONDS * 2 + 4096
MAX_QUESTION_CHARACTERS = 700
QUESTIONS_PER_RUN = 12
PLAYS_PER_REPLY = 5
logger = logging.getLogger(__name__)


class DemoQuestion(BaseModel):
    text: str = Field(min_length=1, max_length=MAX_QUESTION_CHARACTERS)


def demo_voice_configuration_issue():
    keys = {"sarvam": "SARVAM_API_KEY", "openai": "OPENAI_API_KEY", "elevenlabs": "ELEVENLABS_API_KEY"}
    model = os.getenv("SABHA_AGENT_PROVIDER", "sarvam")
    stt = os.getenv("SABHA_STT_PROVIDER", "sarvam")
    tts = os.getenv("SABHA_TTS_PROVIDER", "sarvam")
    if model not in ("sarvam", "openai") or stt not in ("sarvam", "openai") or tts not in keys:
        return "Check the agent, transcription, and speech provider settings in the server environment."
    missing = [key for key in dict.fromkeys(keys[provider] for provider in (model, stt, tts)) if not os.getenv(key)]
    if tts == "elevenlabs" and not os.getenv("ELEVENLABS_VOICE_ID"):
        missing.append("ELEVENLABS_VOICE_ID")
    if missing:
        return f"Set {' and '.join(missing)} in the server environment, then restart Sabha AI."
    return None


def configured_daily_limit():
    value = os.getenv("SABHA_DEMO_VOICE_DAILY_LIMIT")
    if value is None:
        return None
    try:
        limit = int(value)
    except ValueError:
        limit = 0
    if not 1 <= limit <= 2_147_483_647:
        raise ValueError("Set SABHA_DEMO_VOICE_DAILY_LIMIT to a positive whole number up to 2147483647.")
    return limit


def initialize_demo_voice(store):
    with store.connect() as db:
        db.execute(f"""CREATE TABLE IF NOT EXISTS {store.table('demo_voice_replies')} (
            room_id TEXT NOT NULL REFERENCES {store.table('rooms')}(id) ON DELETE CASCADE,
            id TEXT NOT NULL, answer TEXT, plays INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (room_id, id)
        )""")
        db.execute(f"""CREATE TABLE IF NOT EXISTS {store.table('demo_voice_daily_usage')} (
            day TEXT PRIMARY KEY, starts INTEGER NOT NULL
        )""")


def _reserve_provider_starts(room, limit, amount):
    if limit is None:
        return
    table = room.store.table("demo_voice_daily_usage")
    day = datetime.now(timezone.utc).date().isoformat()
    usage = room.execute(f"""INSERT INTO {table} AS daily (day, starts)
        SELECT ?, ? WHERE ? <= ?
        ON CONFLICT (day) DO UPDATE SET starts = daily.starts + excluded.starts
        WHERE daily.starts + excluded.starts <= ? RETURNING starts""",
                         (day, amount, amount, limit, limit)).fetchone()
    if usage is None:
        raise HTTPException(429, "The demo has reached today’s voice limit. You can still explore the release board.")


def _reserve_question(store, room_id, daily_limit, provider_starts):
    table = store.table("demo_voice_replies")
    with store.turn(room_id) as room:
        count, = room.execute(f"SELECT COUNT(*) FROM {table} WHERE room_id = ?", (room_id,)).fetchone()
        if count >= QUESTIONS_PER_RUN:
            raise HTTPException(429, "This demo run has reached its voice question limit.")
        _reserve_provider_starts(room, daily_limit, provider_starts)
        reply_id = str(uuid4())
        room.execute(f"INSERT INTO {table} (room_id, id) VALUES (?, ?)", (room_id, reply_id))
        return reply_id


def _reply_text(store, room_id, reply_id, daily_limit):
    table = store.table("demo_voice_replies")
    with store.turn(room_id) as room:
        reply = room.execute(f"SELECT answer, plays FROM {table} WHERE room_id = ? AND id = ?",
                             (room_id, reply_id)).fetchone()
        if reply is None or reply[0] is None:
            raise HTTPException(404, "Spoken reply not found in this demo run.")
        answer, plays = reply
        if plays >= PLAYS_PER_REPLY:
            raise HTTPException(429, "This reply has reached its playback limit.")
        _reserve_provider_starts(room, daily_limit, 1)
        room.execute(f"UPDATE {table} SET plays = plays + 1 WHERE room_id = ? AND id = ?", (room_id, reply_id))
        return answer


async def _read_wav(request, limit):
    if request.headers.get("content-type", "").split(";", 1)[0].strip().lower() != "audio/wav":
        raise HTTPException(415, "Expected a WAV recording.")
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > limit:
            raise HTTPException(413, "This recording is too long for the demo.")
        data.extend(chunk)
    return data


def _validate_question_audio(data):
    with wave.open(BytesIO(data), "rb") as recording:
        if (recording.getframerate(), recording.getnchannels(), recording.getsampwidth()) != (SAMPLE_RATE, 1, 2):
            raise wave.Error("Expected mono PCM")
        frames = recording.getnframes()
        if frames < 1 or frames > SAMPLE_RATE * MAX_QUESTION_SECONDS or len(recording.readframes(frames)) != frames * 2:
            raise wave.Error("Expected complete recording within the duration limit")


def demo_voice_routes(store, enabled, room_for_demo, read_demo, model, transcribe, speech, score_turn, daily_limit=None,
                      *, disabled_reason):
    router = APIRouter()

    def voice_room(demo_id):
        if not enabled:
            raise HTTPException(503, disabled_reason)
        return room_for_demo(demo_id)

    def respond(demo_id, room_id, reply_id, transcript, timings):
        transcript = transcript.strip()
        if not transcript:
            raise HTTPException(422, "I didn’t catch any words. Try asking again.")
        if len(transcript) > MAX_QUESTION_CHARACTERS:
            raise HTTPException(422, "Ask a shorter question about this demo.")
        state = read_demo(demo_id)
        started = perf_counter()
        try:
            selections = select_facts(model, transcript, state)
        except (HTTPError, URLError, TimeoutError, ValueError, KeyError, TypeError, AttributeError) as error:
            if isinstance(error, HTTPError):
                error.close()
            logger.warning("Demo fact selection failed (%s)", type(error).__name__)
            selections = []
        timings["select_facts"] = perf_counter() - started
        # The model can take several seconds. Render current markers after selection.
        answer, sources = render_answer(selections, read_demo(demo_id)) if selections else (UNKNOWN_ANSWER, [])
        with store.connect() as db:
            store.execute(db, f"UPDATE {store.table('demo_voice_replies')} SET answer = ? WHERE room_id = ? AND id = ?",
                          (answer, room_id, reply_id))
        return {"transcript": transcript, "answer": answer, "sources": sources,
                "speech_url": f"/api/demos/{demo_id}/voice/{reply_id}/speech"}

    @router.get("/api/demo/voice")
    def voice_status(response: Response):
        response.headers["Cache-Control"] = "no-store"
        return {"available": True} if enabled else {"available": False, "detail": disabled_reason}

    @router.post("/api/demos/{demo_id}/voice/end-of-turn")
    async def score(demo_id: UUID, request: Request, response: Response):
        await run_in_threadpool(voice_room, str(demo_id))
        data = await _read_wav(request, MAX_PROBE_BYTES)
        try:
            samples = read_probe(data)
        except (wave.Error, EOFError) as error:
            raise HTTPException(422, "Turn detection needs 16 kHz mono WAV audio.") from error
        try:
            started = perf_counter()
            complete = await run_in_threadpool(score_turn, samples)
        except Exception:
            raise HTTPException(503, "Smart Turn is unavailable. Listening for a pause.") from None
        response.headers["Server-Timing"] = server_timing({"smart_turn": perf_counter() - started})
        return {"complete": complete}

    @router.post("/api/demos/{demo_id}/voice")
    async def ask_by_voice(demo_id: UUID, request: Request, response: Response):
        run_id = str(demo_id)
        room_id = await run_in_threadpool(voice_room, run_id)
        recording = await _read_wav(request, MAX_QUESTION_BYTES)
        try:
            _validate_question_audio(recording)
        except (wave.Error, EOFError) as error:
            raise HTTPException(422, "Ask a question using up to 30 seconds of 16 kHz mono WAV audio.") from error
        reply_id = await run_in_threadpool(_reserve_question, store, room_id, daily_limit, 2)
        with TemporaryDirectory(prefix="sabha-demo-voice-") as directory:
            path = Path(directory) / "question.wav"
            path.write_bytes(recording)
            try:
                started = perf_counter()
                transcript = await run_in_threadpool(transcribe, path)
            except HTTPError as error:
                error.close()
                raise HTTPException(502, "The speech provider couldn’t transcribe your question.") from None
            except (URLError, TimeoutError, ValueError, KeyError):
                raise HTTPException(502, "The speech provider couldn’t transcribe your question.") from None
            timings = {"transcribe": perf_counter() - started}
        response.headers["Cache-Control"] = "no-store"
        result = await run_in_threadpool(respond, run_id, room_id, reply_id, transcript, timings)
        response.headers["Server-Timing"] = server_timing(timings)
        return result

    @router.post("/api/demos/{demo_id}/ask")
    def ask_by_text(demo_id: UUID, body: DemoQuestion, response: Response):
        room_id = voice_room(str(demo_id))
        transcript = body.text.strip()
        if not transcript:
            raise HTTPException(422, "Enter a question about this demo.")
        reply_id = _reserve_question(store, room_id, daily_limit, 1)
        response.headers["Cache-Control"] = "no-store"
        timings = {}
        result = respond(str(demo_id), room_id, reply_id, transcript, timings)
        response.headers["Server-Timing"] = server_timing(timings)
        return result

    @router.get("/api/demos/{demo_id}/voice/{reply_id}/speech")
    def play_speech(demo_id: UUID, reply_id: UUID):
        room_id = voice_room(str(demo_id))
        answer = _reply_text(store, room_id, str(reply_id), daily_limit)
        try:
            started = perf_counter()
            audio = speech(answer)
        except HTTPError as error:
            error.close()
            raise HTTPException(502, "The voice provider couldn’t speak this reply.") from None
        except (URLError, TimeoutError):
            raise HTTPException(502, "The voice provider couldn’t speak this reply.") from None
        return SpeechStream(audio, {"Cache-Control": "private, no-store",
                                    "Server-Timing": server_timing({"tts_headers": perf_counter() - started})})

    return router
