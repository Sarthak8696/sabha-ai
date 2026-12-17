"""Read-only voice questions about a single competition demo run."""

import asyncio
import logging
import os
import wave
from contextlib import suppress
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from time import perf_counter
from typing import Annotated
from urllib.error import HTTPError, URLError
from uuid import UUID, uuid4

from fastapi import APIRouter, Header, HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from sabha.agent import ToolBudgetExceeded
from sabha.demo_answers import UNKNOWN_ANSWER, answer_question
from sabha.providers.turn import MAX_PROBE_BYTES, SAMPLE_RATE, read_probe
from sabha.storage.demo_chats import ChatLimitReached, ChatNotFound, DemoChats
from sabha.voice_stream import LIVE_REPLY_TYPE, encode_audio_clip, voice_event
from sabha.web import SpeechStream, server_timing


MAX_QUESTION_SECONDS = 30
MAX_QUESTION_BYTES = SAMPLE_RATE * MAX_QUESTION_SECONDS * 2 + 4096
MAX_QUESTION_CHARACTERS = 700
QUESTIONS_PER_RUN = 12
PLAYS_PER_REPLY = 5
# Says which limit a 429 hit, so the page knows whether a fresh run would help.
LIMIT_RUN = {"X-Sabha-Limit": "run"}
LIMIT_DAY = {"X-Sabha-Limit": "day"}
LIMIT_REPLY = {"X-Sabha-Limit": "reply"}
PreviousTopics = Annotated[str, Header(alias="X-Sabha-Topics", max_length=300)]
ChatId = Annotated[UUID | None, Header(alias="X-Sabha-Chat")]
BROWSER_COOKIE = "sabha_demo_browser"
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
        DemoChats(store).initialize(db)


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
        raise HTTPException(429, "The demo has reached today’s voice limit. You can still explore the release board.",
                            headers=LIMIT_DAY)


def _reserve_question(store, room_id, daily_limit, provider_starts):
    table = store.table("demo_voice_replies")
    with store.turn(room_id) as room:
        count, = room.execute(f"SELECT COUNT(*) FROM {table} WHERE room_id = ?", (room_id,)).fetchone()
        if count >= QUESTIONS_PER_RUN:
            raise HTTPException(429, f"This demo run has used all {QUESTIONS_PER_RUN} of its questions.", headers=LIMIT_RUN)
        _reserve_provider_starts(room, daily_limit, provider_starts)
        reply_id = str(uuid4())
        room.execute(f"INSERT INTO {table} (room_id, id) VALUES (?, ?)", (room_id, reply_id))
        return reply_id


def _reply_text(store, chats, room_id, reply_id, browser, daily_limit):
    table = store.table("demo_voice_replies")
    with store.turn(room_id) as room:
        owner = chats.owner_of_reply(room, reply_id)
        if owner is not None and owner != browser:
            raise HTTPException(404, "Spoken reply not found in this demo run.")
        reply = room.execute(f"SELECT answer, plays FROM {table} WHERE room_id = ? AND id = ?",
                             (room_id, reply_id)).fetchone()
        if reply is None or reply[0] is None:
            raise HTTPException(404, "Spoken reply not found in this demo run.")
        answer, plays = reply
        if plays >= PLAYS_PER_REPLY:
            raise HTTPException(429, "This reply has reached its playback limit.", headers=LIMIT_REPLY)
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
    chats = DemoChats(store)

    def browser_id(request, response=None):
        value = request.cookies.get(BROWSER_COOKIE)
        if value:
            try:
                return str(UUID(value))
            except ValueError:
                pass
        if response is None:
            return None
        value = str(uuid4())
        response.set_cookie(BROWSER_COOKIE, value, httponly=True, samesite="lax",
                            secure=request.url.scheme == "https", max_age=31536000)
        return value

    def speech_url(demo_id, reply_id):
        return f"/api/demos/{demo_id}/voice/{reply_id}/speech"

    def read_chat(room_id, browser, chat_id):
        try:
            return chats.read(room_id, browser, str(chat_id))
        except ChatNotFound:
            raise HTTPException(404, "Chat not found in this demo run.") from None

    @router.get("/api/demos/{demo_id}/chats")
    def list_chats(demo_id: UUID, request: Request, response: Response):
        room_id = room_for_demo(str(demo_id))
        response.headers["Cache-Control"] = "no-store"
        return chats.list(room_id, browser_id(request, response))

    @router.post("/api/demos/{demo_id}/chats", status_code=201)
    def create_chat(demo_id: UUID, request: Request, response: Response):
        room_id = room_for_demo(str(demo_id))
        try:
            return chats.create(room_id, browser_id(request, response))
        except ChatLimitReached:
            raise HTTPException(429, "This demo run has reached its chat limit.", headers=LIMIT_RUN) from None

    @router.get("/api/demos/{demo_id}/chats/{chat_id}")
    def get_chat(demo_id: UUID, chat_id: UUID, request: Request, response: Response):
        room_id = room_for_demo(str(demo_id))
        chat = read_chat(room_id, browser_id(request), chat_id)
        response.headers["Cache-Control"] = "no-store"
        for turn in chat["turns"]:
            turn["speech_url"] = speech_url(demo_id, turn.pop("reply_id"))
        return chat

    def voice_room(demo_id):
        if not enabled:
            raise HTTPException(503, disabled_reason)
        return room_for_demo(demo_id)

    def respond(demo_id, room_id, reply_id, transcript, timings, previous_topics, chat, *, on_sentence=None, cancelled=None):
        transcript = transcript.strip()
        if not transcript:
            raise HTTPException(422, "I didn’t catch any words. Try asking again.")
        if len(transcript) > MAX_QUESTION_CHARACTERS:
            raise HTTPException(422, "Ask a shorter question about this demo.")
        turns = chat["turns"] if chat else []
        history = [{"question": turn["transcript"], "answer": turn["answer"], "topic_ids": turn["topic_ids"]} for turn in turns]
        topics = next((turn["topic_ids"] for turn in reversed(turns) if turn["topic_ids"]), []) if chat else (
            previous_topics.split(",", 3)[:3] if previous_topics else []
        )
        prepaid = True
        spoken = False

        def reserve_model_call():
            nonlocal prepaid
            if cancelled is not None and cancelled.is_set():
                raise HTTPException(499, "The voice request closed.")
            if prepaid:
                prepaid = False
            elif daily_limit is not None:
                with store.turn(room_id) as room:
                    _reserve_provider_starts(room, daily_limit, 1)

        started = perf_counter()

        def send_sentence(sentence):
            nonlocal spoken
            if cancelled is not None and cancelled.is_set():
                raise HTTPException(499, "The voice request closed.")
            on_sentence(sentence)
            spoken = True

        try:
            answer, sources, topics = answer_question(model, lambda: read_demo(demo_id), transcript, history,
                                                     topics, reserve_model_call,
                                                     on_sentence=send_sentence if on_sentence is not None else None)
        except HTTPError as error:
            status = error.code
            error.close()
            logger.warning("Demo answer provider returned HTTP %s", status)
            raise HTTPException(502, "The answer provider couldn’t process the question. Try again.") from None
        except (URLError, TimeoutError):
            logger.warning("Couldn’t reach the demo answer provider")
            raise HTTPException(502, "Couldn’t reach the answer provider. Try again.") from None
        except (ValueError, KeyError, TypeError, AttributeError, ToolBudgetExceeded) as error:
            logger.warning("Workspace answer failed (%s)", type(error).__name__)
            if spoken:
                raise HTTPException(502, "The spoken reply was interrupted. Try again.") from None
            answer, sources, topics = UNKNOWN_ANSWER, [], []
        timings["workspace_agent"] = perf_counter() - started
        with store.turn(room_id) as room:
            room.execute(f"UPDATE {chats.replies} SET answer = ? WHERE room_id = ? AND id = ?",
                         (answer, room_id, reply_id))
            summary = chats.append(room, chat["id"], reply_id, transcript, sources, topics) if chat else None
        return {"transcript": transcript, "answer": answer, "sources": sources, "topic_ids": topics,
                "speech_url": speech_url(demo_id, reply_id), "chat": summary}

    def synthesize_clip(room_id, sentence):
        if daily_limit is not None:
            with store.turn(room_id) as room:
                _reserve_provider_starts(room, daily_limit, 1)
        return encode_audio_clip(speech, sentence)

    async def spoken_events(demo_id, room_id, reply_id, transcript, timings, previous_topics, chat):
        loop = asyncio.get_running_loop()
        events = asyncio.Queue()
        stopped = Event()

        def on_sentence(sentence):
            if not stopped.is_set():
                loop.call_soon_threadsafe(events.put_nowait, ("sentence", sentence))

        async def generate():
            try:
                reply = await run_in_threadpool(respond, demo_id, room_id, reply_id, transcript, timings,
                                                previous_topics, chat, on_sentence=on_sentence, cancelled=stopped)
            except HTTPException as error:
                await events.put(("error", error.detail))
            except Exception:
                logger.exception("Couldn't complete streamed workspace answer")
                await events.put(("error", "Couldn’t finish the reply. Try again."))
            else:
                await events.put(("reply", reply))

        producer = asyncio.create_task(generate())
        play_audio = True
        try:
            yield voice_event("transcript", text=transcript)
            while True:
                kind, result = await events.get()
                if kind == "error":
                    yield voice_event(kind, detail=result)
                    return
                if kind == "reply":
                    yield voice_event(kind, reply=result)
                    return
                yield voice_event(kind, text=result)
                if not play_audio:
                    continue
                try:
                    clip = await run_in_threadpool(synthesize_clip, room_id, result)
                except HTTPError as error:
                    error.close()
                    play_audio = False
                except (HTTPException, URLError, TimeoutError, ValueError):
                    play_audio = False
                if play_audio:
                    yield voice_event("audio", mp3=clip)
                else:
                    yield voice_event("speech_error", detail="Couldn’t play the full reply. You can read it below.")
        finally:
            stopped.set()
            producer.cancel()
            with suppress(asyncio.CancelledError):
                await producer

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
    async def ask_by_voice(demo_id: UUID, request: Request, response: Response,
                           previous_topics: PreviousTopics = "", chat_id: ChatId = None):
        run_id = str(demo_id)
        room_id = await run_in_threadpool(voice_room, run_id)
        chat = await run_in_threadpool(read_chat, room_id, browser_id(request), chat_id) if chat_id else None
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
        if request.headers.get("Accept") == LIVE_REPLY_TYPE:
            return StreamingResponse(spoken_events(run_id, room_id, reply_id, transcript, timings, previous_topics, chat),
                                     media_type=LIVE_REPLY_TYPE,
                                     headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})
        result = await run_in_threadpool(respond, run_id, room_id, reply_id, transcript, timings, previous_topics, chat)
        response.headers["Server-Timing"] = server_timing(timings)
        return result

    @router.post("/api/demos/{demo_id}/ask")
    def ask_by_text(demo_id: UUID, body: DemoQuestion, request: Request, response: Response,
                    previous_topics: PreviousTopics = "", chat_id: ChatId = None):
        room_id = voice_room(str(demo_id))
        chat = read_chat(room_id, browser_id(request), chat_id) if chat_id else None
        transcript = body.text.strip()
        if not transcript:
            raise HTTPException(422, "Enter a question about this demo.")
        reply_id = _reserve_question(store, room_id, daily_limit, 1)
        response.headers["Cache-Control"] = "no-store"
        timings = {}
        result = respond(str(demo_id), room_id, reply_id, transcript, timings, previous_topics, chat)
        response.headers["Server-Timing"] = server_timing(timings)
        return result

    @router.get("/api/demos/{demo_id}/voice/{reply_id}/speech")
    def play_speech(demo_id: UUID, reply_id: UUID, request: Request):
        room_id = voice_room(str(demo_id))
        answer = _reply_text(store, chats, room_id, str(reply_id), browser_id(request), daily_limit)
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
