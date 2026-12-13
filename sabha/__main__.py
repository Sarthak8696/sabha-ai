"""Run a local Sabha AI agent with a persistent session."""

import argparse
import importlib
import json
import os
import wave
from functools import partial
from pathlib import Path
from subprocess import CalledProcessError
from urllib.error import URLError
from uuid import UUID

from sabha.agent import Agent, Context
from sabha.connectors.registry import load_connectors
from sabha.providers.chat import OpenAIModel, SarvamModel
from sabha.providers.speech import TRANSCRIPTION_PROMPT, OpenAIVoice, SarvamSpeech, SarvamTranscriber, listen
from sabha.skills.standup import Standup
from sabha.storage.control_plane import PostgresControlPlane
from sabha.storage.local import AgentMemory, ProductStore


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("message", nargs="?")
    parser.add_argument("--listen", action="store_true", help="Record one update from the Mac microphone")
    parser.add_argument("--seconds", type=int, default=8, help="Recording duration (default: 8 seconds)")
    parser.add_argument("--mic-device", default="default", help="AVFoundation audio device index or name")
    parser.add_argument("--stt", choices=("sarvam", "openai"), default="sarvam",
                        help="Transcription provider when --listen is enabled")
    parser.add_argument("--speak", action="store_true", help="Play Sabha AI's reply aloud")
    parser.add_argument("--tts", choices=("openai", "sarvam"), default="sarvam",
                        help="Speech output provider when --speak is enabled")
    parser.add_argument("--agent-provider", choices=("sarvam", "openai"), default="sarvam")
    parser.add_argument("--agent-model", help="Override the selected provider's model")
    parser.add_argument("--session", required=True)
    parser.add_argument("--speaker", required=True)
    parser.add_argument("--participant", action="append", default=[])
    args = parser.parse_args()
    if args.listen == (args.message is not None):
        parser.error("provide either a message or --listen")
    if args.listen and not 1 <= args.seconds <= 60:
        parser.error("--seconds must be between 1 and 60")
    sarvam_key = os.getenv("SARVAM_API_KEY")
    openai_key = os.getenv("OPENAI_API_KEY")
    providers = {args.agent_provider}
    if args.listen:
        providers.add(args.stt)
    if args.speak:
        providers.add(args.tts)
    if "sarvam" in providers and not sarvam_key:
        parser.error("set SARVAM_API_KEY to use Sarvam")
    if "openai" in providers and not openai_key:
        parser.error("set OPENAI_API_KEY to use OpenAI")
    if args.agent_provider == "sarvam":
        model = SarvamModel(sarvam_key, args.agent_model or os.getenv("SARVAM_MODEL"))
    else:
        model_name = args.agent_model or os.getenv("OPENAI_MODEL")
        if not model_name:
            parser.error("set OPENAI_MODEL or pass --agent-model")
        model = OpenAIModel(openai_key, model_name)

    state = Path(os.getenv("SABHA_DATA_DIR", ".sabha"))
    state.mkdir(parents=True, exist_ok=True)
    memory = AgentMemory(state / "agent.sqlite3", model.summarize)
    skills = [Standup(ProductStore(state / "product.sqlite3"))]
    session = args.session
    dsn = os.getenv("SABHA_CONTROL_DSN")
    if dsn:
        account_id = UUID(os.environ["SABHA_ACCOUNT_ID"])
        connector_config = PostgresControlPlane(dsn).connectors(account_id)
        session = f"{account_id}:{session}"
    else:
        connector_config = json.loads(os.getenv("SABHA_CONNECTORS", "[]"))
    connectors = load_connectors(connector_config, os.environ)
    for plugin in filter(None, os.getenv("SABHA_SKILLS", "").split(",")):
        module, factory = plugin.split(":", 1)
        skills.append(getattr(importlib.import_module(module), factory)())

    context = Context(session, args.speaker, tuple(args.participant or [args.speaker]))
    message = args.message
    if args.listen:
        if args.stt == "sarvam":
            transcribe = SarvamTranscriber(sarvam_key, os.getenv("SARVAM_STT_MODEL"),
                                           os.getenv("SARVAM_STT_LANGUAGE")).transcribe
        else:
            transcribe = partial(OpenAIVoice(openai_key).transcribe, prompt=TRANSCRIPTION_PROMPT)
        try:
            message = listen(transcribe, args.seconds, args.mic_device)
        except (OSError, URLError, CalledProcessError, wave.Error, EOFError) as error:
            parser.exit(1, f"Microphone capture or transcription failed: {error}\n")
        if not message:
            parser.exit(1, "No speech transcribed. Try recording again.\n")
        print(f"Heard: {message}", flush=True)
    reply = Agent(model, skills, connectors=connectors).run(context, message, memory.context(session))
    memory.record(session, args.speaker, message, reply)
    print(reply, flush=True)
    if args.speak and reply:
        try:
            speech = SarvamSpeech.from_environment(sarvam_key) if args.tts == "sarvam" else OpenAIVoice(openai_key)
            speech.speak(reply)
        except (OSError, URLError, CalledProcessError, ValueError) as error:
            parser.exit(1, f"Reply saved, but voice playback failed: {error}\n")


if __name__ == "__main__":
    main()
