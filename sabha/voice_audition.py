"""Generate the same fictional meeting lines with several Sabha AI voices."""

import argparse
import os
from pathlib import Path
from urllib.error import HTTPError

from sabha.providers.speech import SarvamSpeech


LINES = (
    "Priya, you’re up.\n"
    "Is checkout still blocked on staging credentials?\n"
    "ठीक है, credentials मिलते ही update कर देना।"
)
VOICES = (
    ("01-zarina.mp3", "zarina_en_conversation"),
    ("02-simran.mp3", "simran_en_conversation"),
    ("03-roopa.mp3", "roopa_en_conversational"),
)
HINGLISH_VOICE = ("04-simran-hinglish.mp3", "simran_enhi_companion")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output_dir", type=Path, help="Directory for the audition MP3s")
    parser.add_argument("--include-hinglish", action="store_true", help="Add a fourth clip with Simran’s Hinglish voice")
    args = parser.parse_args()
    if not (key := os.getenv("SARVAM_API_KEY")):
        parser.error("Set SARVAM_API_KEY to generate voice samples.")

    voices = (*VOICES, HINGLISH_VOICE) if args.include_hinglish else VOICES
    directory = args.output_dir.expanduser()
    outputs = [(directory / filename, speaker) for filename, speaker in voices]
    try:
        directory.mkdir(parents=True, exist_ok=True)
        for path, _ in outputs:
            if path.exists() or path.is_symlink():
                parser.error(f"{path} already exists. Choose another output directory.")
    except OSError as error:
        parser.error(f"Couldn’t prepare {directory}: {error.strerror}.")

    for path, speaker in outputs:
        try:
            with SarvamSpeech(key, speaker=speaker).open_audio(LINES) as response:
                audio = response.read()
            if not audio:
                parser.exit(1, f"Sarvam returned an empty clip for {speaker}.\n")
            with path.open("xb") as output:
                output.write(audio)
        except HTTPError as error:
            error.close()
            parser.exit(1, f"Sarvam couldn’t generate {speaker} (HTTP {error.code}).\n")
        except OSError as error:
            parser.exit(1, f"Couldn’t save {path}: {error}.\n")
        print(path, flush=True)


if __name__ == "__main__":
    main()
