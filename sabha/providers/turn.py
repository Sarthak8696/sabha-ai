"""Local end-of-turn inference with Pipecat's Smart Turn v3.2."""

import os
import wave
from functools import lru_cache
from io import BytesIO
from threading import Lock

SAMPLE_RATE = 16_000
WINDOW_SECONDS = 8
MAX_PROBE_BYTES = SAMPLE_RATE * WINDOW_SECONDS * 2 + 44
MODEL_REPO = "pipecat-ai/smart-turn-v3"
MODEL_REVISION = "f766f81d3cfdf7737ac64aad813d91bbfd56bf93"
MODEL_FILE = "smart-turn-v3.2-cpu.onnx"
_load_lock = Lock()


def read_probe(body: bytes) -> bytes:
    with wave.open(BytesIO(body), "rb") as audio:
        if (audio.getframerate(), audio.getnchannels(), audio.getsampwidth()) != (SAMPLE_RATE, 1, 2):
            raise wave.Error("Expected 16 kHz mono 16-bit PCM.")
        if not 0 < audio.getnframes() <= SAMPLE_RATE * WINDOW_SECONDS:
            raise wave.Error("Expected up to eight seconds of audio.")
        samples = audio.readframes(audio.getnframes())
        if len(samples) != audio.getnframes() * 2:
            raise wave.Error("Incomplete audio.")
        return samples


@lru_cache(maxsize=1)
def _load_smart_turn():
    import onnxruntime as ort
    from huggingface_hub import hf_hub_download
    from transformers import WhisperFeatureExtractor

    path = os.getenv("SABHA_SMART_TURN_MODEL") or hf_hub_download(
        MODEL_REPO, MODEL_FILE, revision=MODEL_REVISION, etag_timeout=5,
    )
    options = ort.SessionOptions()
    options.intra_op_num_threads = 1
    options.inter_op_num_threads = 1
    session = ort.InferenceSession(path, sess_options=options, providers=["CPUExecutionProvider"])
    return session, WhisperFeatureExtractor(chunk_length=WINDOW_SECONDS)


def load_smart_turn():
    with _load_lock:
        return _load_smart_turn()


def end_of_turn(samples: bytes) -> bool:
    import numpy as np

    session, extractor = load_smart_turn()
    window = SAMPLE_RATE * WINDOW_SECONDS
    audio = np.frombuffer(samples, dtype="<i2").astype(np.float32) / 32768.0
    audio = np.pad(audio, (window - audio.size, 0))
    features = extractor(audio, sampling_rate=SAMPLE_RATE, return_tensors="np",
                         padding="max_length", max_length=window, do_normalize=True).input_features
    probability = session.run(None, {"input_features": features})[0].item()
    # Prefer a longer pause to interrupting when the model is uncertain.
    return bool(probability >= 0.7)
