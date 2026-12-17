import json
import unittest
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from sabha.providers.speech import TRANSCRIPTION_PROMPT, OpenAIVoice


class Response(BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


def transcribed(text, *, prompt=TRANSCRIPTION_PROMPT):
    with TemporaryDirectory() as directory:
        recording = Path(directory) / "update.wav"
        recording.write_bytes(b"RIFF")
        body = Response(json.dumps({"text": text}).encode())
        with patch("sabha.providers.speech.urlopen", return_value=body):
            return OpenAIVoice("fixture-key").transcribe(recording, prompt=prompt)


class PromptEchoTests(unittest.TestCase):
    def test_a_clip_that_comes_back_as_only_the_hint_is_empty(self):
        self.assertEqual(transcribed(TRANSCRIPTION_PROMPT), "")

    def test_the_hint_repeated_or_reformatted_is_still_empty(self):
        for echoed in (f"{TRANSCRIPTION_PROMPT} {TRANSCRIPTION_PROMPT}",
                       f"  {TRANSCRIPTION_PROMPT}\n",
                       TRANSCRIPTION_PROMPT.lower(),
                       TRANSCRIPTION_PROMPT.replace(" ", "  ")):
            with self.subTest(echoed=echoed):
                self.assertEqual(transcribed(echoed), "")

    def test_words_spoken_next_to_an_echoed_hint_are_kept(self):
        self.assertEqual(transcribed(f"{TRANSCRIPTION_PROMPT} I finished the login fix."),
                         "I finished the login fix.")
        self.assertEqual(transcribed(f"I am blocked on staging. {TRANSCRIPTION_PROMPT}"),
                         "I am blocked on staging.")

    def test_ordinary_speech_is_returned_unchanged(self):
        self.assertEqual(transcribed("  Sabha, create a ticket for the slow login page. "),
                         "Sabha, create a ticket for the slow login page.")

    def test_no_hint_means_nothing_is_removed(self):
        self.assertEqual(transcribed(TRANSCRIPTION_PROMPT, prompt=""), TRANSCRIPTION_PROMPT)


if __name__ == "__main__":
    unittest.main()
