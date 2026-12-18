"""Speech provider adapters and local microphone capture."""

import json
import mimetypes
import os
import re
import subprocess
import wave
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import quote
from urllib.request import Request, urlopen
from uuid import uuid4


SARVAM_DEFAULT_SPEAKER = "zarina_en_conversation"
MAX_AUDIO_BYTES = 4 * 1024 * 1024
TRANSCRIPTION_PROMPT = "The meeting assistant is called Sabha AI, and participants often call it Sabha."


def without_prompt_echo(text, prompt):
    """Drop the transcription hint when the model repeats it, as it does for silence and noise."""
    words = prompt.split()
    if not words:
        return text
    echo = re.compile(r"\s*" + r"\s+".join(re.escape(word) for word in words) + r"\s*", re.IGNORECASE)
    return echo.sub(" ", text).strip()


def multipart_audio(url, headers, fields, recording):
    boundary = uuid4().hex
    media_type = mimetypes.guess_type(recording.name)[0] or "application/octet-stream"
    prefix = "".join(
        f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'
        for name, value in fields.items()
    ) + (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="file"; filename="recording{recording.suffix}"\r\n'
        f"Content-Type: {media_type}\r\n\r\n"
    )
    body = prefix.encode() + recording.read_bytes() + f"\r\n--{boundary}--\r\n".encode()
    return Request(url, data=body, headers={**headers, "Content-Type": f"multipart/form-data; boundary={boundary}"})


def transcribe_recording(transcribe, path, *, max_seconds=None):
    size = path.stat().st_size
    if path.suffix != ".wav" or (max_seconds is None and size <= MAX_AUDIO_BYTES):
        return transcribe(path)
    with wave.open(str(path), "rb") as recording:
        max_frames = (MAX_AUDIO_BYTES - 4096) // (recording.getnchannels() * recording.getsampwidth())
        max_frames = min(recording.getframerate() * (max_seconds or 60), max_frames)
        if max_frames < 1:
            raise wave.Error("Invalid WAV format")
        if size <= MAX_AUDIO_BYTES and recording.getnframes() <= max_frames:
            return transcribe(path)
        parts = []
        with TemporaryDirectory(prefix="sabha-segment-") as directory:
            segment = Path(directory) / "segment.wav"
            while frames := recording.readframes(max_frames):
                with wave.open(str(segment), "wb") as output:
                    output.setparams(recording.getparams())
                    output.writeframes(frames)
                if text := transcribe(segment).strip():
                    parts.append(text)
        return "\n".join(parts)


class SarvamTranscriber:
    def __init__(self, key, model=None, language=None):
        self.key = key
        self.model = model or "saaras:v4"
        self.language = language or "unknown"

    def transcribe(self, recording):
        return transcribe_recording(self._transcribe_clip, recording, max_seconds=30)

    def _transcribe_clip(self, recording):
        fields = {"model": self.model, "mode": "transcribe", "language_code": self.language}
        if self.model == "saaras:v4":
            fields["keyterms"] = json.dumps(["Sabha AI", "Sabha"])
        request = multipart_audio("https://api.sarvam.ai/speech-to-text",
                                  {"api-subscription-key": self.key}, fields, recording)
        with urlopen(request, timeout=30) as response:
            return json.load(response)["transcript"].strip()


def _voice_setting(name, default, minimum, maximum):
    try:
        value = float(os.getenv(name, str(default)))
    except ValueError:
        value = None
    if value is None or not minimum <= value <= maximum:
        raise ValueError(f"Set {name} to a number between {minimum:g} and {maximum:g}.")
    return value


class SarvamSpeech:
    def __init__(self, key, speaker=SARVAM_DEFAULT_SPEAKER, language="en-IN", *, pace=1.0, temperature=0.6):
        self.key = key
        self.speaker = speaker
        self.language = language
        self.pace = pace
        self.temperature = temperature

    @classmethod
    def from_environment(cls, key):
        return cls(
            key, os.getenv("SARVAM_SPEAKER", SARVAM_DEFAULT_SPEAKER), os.getenv("SARVAM_LANGUAGE", "en-IN"),
            pace=_voice_setting("SARVAM_TTS_PACE", 1.0, 0.5, 2.0),
            temperature=_voice_setting("SARVAM_TTS_TEMPERATURE", 0.6, 0.01, 1.0),
        )

    def open_audio(self, text: str):
        request = Request("https://api.sarvam.ai/text-to-speech/stream", data=json.dumps({
            "text": text, "model": "bulbul:v4-flash", "speaker": self.speaker,
            "language_code": self.language, "output_audio_codec": "mp3",
            "pace": self.pace, "temperature": self.temperature,
        }).encode(), headers={"api-subscription-key": self.key, "Content-Type": "application/json"})
        return urlopen(request, timeout=30)

    def speak(self, text: str) -> None:
        command = ["ffplay", "-loglevel", "error", "-nodisp", "-autoexit", "-f", "mp3", "-i", "pipe:0"]
        with self.open_audio(text) as response, subprocess.Popen(command, stdin=subprocess.PIPE) as player:
            try:
                while chunk := response.read1(4096):
                    player.stdin.write(chunk)
                    player.stdin.flush()
                player.stdin.close()
                if code := player.wait():
                    raise subprocess.CalledProcessError(code, command)
            finally:
                if player.poll() is None:
                    player.terminate()


class ElevenLabsSpeech:
    def __init__(self, key, voice_id, model="eleven_flash_v2_5"):
        self.key = key
        self.voice_id = voice_id
        self.model = model

    def open_audio(self, text: str):
        voice = quote(self.voice_id, safe="")
        request = Request(
            f"https://api.elevenlabs.io/v1/text-to-speech/{voice}/stream?output_format=mp3_44100_128",
            data=json.dumps({"text": text, "model_id": self.model}).encode(),
            headers={"xi-api-key": self.key, "Content-Type": "application/json"},
        )
        return urlopen(request, timeout=30)


class OpenAIVoice:
    def __init__(self, key):
        self.authorization = {"Authorization": f"Bearer {key}"}

    def transcribe(self, recording: Path, prompt: str = "") -> str:
        return transcribe_recording(partial(self._transcribe_clip, prompt=prompt), recording)

    def _transcribe_clip(self, recording, *, prompt):
        fields = {"model": "gpt-4o-mini-transcribe"}
        if prompt:
            fields["prompt"] = prompt
        request = multipart_audio("https://api.openai.com/v1/audio/transcriptions", self.authorization, fields, recording)
        with urlopen(request, timeout=30) as response:
            return without_prompt_echo(json.load(response)["text"].strip(), prompt)

    def open_audio(self, text: str, voice: str = "ash"):
        request = Request("https://api.openai.com/v1/audio/speech", data=json.dumps({
            "model": "gpt-4o-mini-tts", "voice": voice, "input": text,
            "speed": 1.2, "response_format": "mp3",
            "instructions": "Brisk, clear, and conversational. Use short natural pauses.",
        }).encode(), headers={**self.authorization, "Content-Type": "application/json"})
        return urlopen(request, timeout=30)

    def speak(self, text: str) -> None:
        with TemporaryDirectory(prefix="sabha-voice-") as directory:
            path = Path(directory) / "reply.mp3"
            with self.open_audio(text) as response:
                path.write_bytes(response.read())
            subprocess.run(["afplay", str(path)], check=True)


def listen(transcribe, seconds: int, device: str) -> str:
    input(f"Press Enter to record {seconds} seconds from microphone {device}. ")
    print("Recording now…", flush=True)
    with TemporaryDirectory(prefix="sabha-voice-") as directory:
        path = Path(directory) / "update.wav"
        subprocess.run([
            "ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin",
            "-f", "avfoundation", "-i", f":{device}", "-t", str(seconds),
            "-ac", "1", "-ar", "16000", str(path),
        ], check=True)
        return transcribe(path)
