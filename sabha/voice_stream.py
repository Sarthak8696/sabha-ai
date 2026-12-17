"""Progressive browser delivery of a saved reply and its spoken sentences."""

import asyncio
import json
import logging
from base64 import b64encode
from contextlib import suppress
from threading import Event
from urllib.error import HTTPError, URLError

from fastapi import HTTPException
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import StreamingResponse


LIVE_REPLY_TYPE = "application/x-ndjson"
MAX_LIVE_CLIP_BYTES = 2 * 1024 * 1024
logger = logging.getLogger(__name__)


def voice_event(kind, **data):
    return json.dumps({"type": kind, **data}, ensure_ascii=False) + "\n"


def encode_audio_clip(speech, sentence):
    with speech(sentence) as audio:
        clip = audio.read(MAX_LIVE_CLIP_BYTES + 1)
    if not clip or len(clip) > MAX_LIVE_CLIP_BYTES:
        raise ValueError("Invalid clip length")
    return b64encode(clip).decode("ascii")


def stream_room_reply(process, speech, initial=None):
    async def stream():
        loop = asyncio.get_running_loop()
        sentences = asyncio.Queue()
        events = asyncio.Queue()
        cancelled = Event()
        published = False

        def enqueue(sentence):
            # The meeting transaction runs in another thread.
            nonlocal published
            if not cancelled.is_set():
                published = True
                loop.call_soon_threadsafe(sentences.put_nowait, sentence)

        async def finish_turn():
            try:
                reply = await run_in_threadpool(process, enqueue, cancelled)
            except HTTPException as error:
                await events.put(("error", {"detail": error.detail}))
            except Exception:
                logger.exception("Couldn't complete streamed meeting turn")
                await events.put(("error", {"detail": "Couldn’t finish this meeting turn. Try again."}))
            else:
                await events.put(("reply", {"reply": reply, "streamed": published}))
            finally:
                await sentences.put(None)

        async def produce_audio():
            try:
                while (sentence := await sentences.get()) is not None:
                    clip = await run_in_threadpool(encode_audio_clip, speech, sentence)
                    await events.put(("audio", {"mp3": clip}))
            except (HTTPError, HTTPException, URLError, TimeoutError, ValueError) as error:
                if isinstance(error, HTTPError):
                    error.close()
                await events.put(("speech_error", {"detail": "The voice cut out. You can replay the reply."}))
            finally:
                await events.put(("audio_done", {}))

        tasks = [asyncio.create_task(finish_turn()), asyncio.create_task(produce_audio())]
        try:
            if initial:
                yield voice_event("transcript", text=initial)
            remaining = {"audio_done", "reply"}
            while remaining:
                kind, data = await events.get()
                remaining.discard(kind)
                if kind != "audio_done":
                    yield voice_event(kind, **data)
                if kind == "error":
                    return
        finally:
            cancelled.set()
            for task in tasks:
                task.cancel()
            for task in tasks:
                with suppress(asyncio.CancelledError):
                    await task

    return StreamingResponse(stream(), media_type=LIVE_REPLY_TYPE,
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})
