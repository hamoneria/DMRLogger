"""Local speech recognition. No network transcription providers."""
from __future__ import annotations

import os
import re
import subprocess
import tempfile
from functools import lru_cache
from pathlib import Path

from dmr_audio import decode, playback_decoder


def speech_language(route: dict, fallback: str) -> str:
    value = (route.get("transcription_language") or route.get("_transcription_language")
             or os.getenv("BM_TRANSCRIBE_LANGUAGE") or fallback)
    return str(value).strip().lower()


@lru_cache(maxsize=1)
def whisper_model(name: str):
    from faster_whisper import WhisperModel

    return WhisperModel(name, device="cpu", compute_type="int8",
                        cpu_threads=int(os.getenv("BM_WHISPER_THREADS", "0")))


def transcribe(wav: Path, model_name: str, language: str) -> str:
    provider = os.getenv("BM_TRANSCRIBE_PROVIDER", "faster-whisper").lower()
    if provider == "local-command":
        # An operator-installed executable, never supplied by a route or recording.
        command = os.environ["BM_TRANSCRIBE_COMMAND"]
        result = subprocess.run([command, str(wav), language, model_name], check=True,
                                stdout=subprocess.PIPE, encoding="utf-8", timeout=600)
        return result.stdout.strip()
    if provider != "faster-whisper":
        raise ValueError("Unknown transcription provider")
    model = whisper_model(model_name)
    if language != "auto" and language not in model.supported_languages:
        raise ValueError("Speech language unsupported by this model")
    segments, _ = model.transcribe(
        str(wav), language=None if language == "auto" else language,
        vad_filter=True, beam_size=5, condition_on_previous_text=False, temperature=0,
    )
    return " ".join(seg.text.strip() for seg in segments).strip()


# Detect repeated syllables as well as longer phrases, including scripts without spaces.
_REPEAT = re.compile(r"(.{1,40}?)\1{4,}")


def usable(text: str) -> bool:
    compact = " ".join(text.casefold().split())
    return bool(compact) and not any(len(m[0]) >= 25 for m in _REPEAT.finditer(compact))


def recognize(meta: dict, wav: Path, decoder: Path, model: str, language: str) -> str:
    """Use classic float PCM first. Allow one retry on the playback signal."""
    if playback_decoder(decoder) != decoder:
        with tempfile.TemporaryDirectory() as tmp:
            speech = Path(tmp) / "speech.wav"
            ambe = Path(meta.get("ambe33_path") or wav.with_suffix(".ambe33"))
            decode(decoder, ambe, speech, meta.get("voice_gaps", []))
            text = transcribe(speech, model, language)
            if usable(text):
                return text
    text = transcribe(wav, model, language)
    return text if usable(text) else ""


def save_transcript(txt: Path, text: str) -> None:
    with tempfile.TemporaryDirectory(dir=txt.parent) as tmp:
        output = Path(tmp) / "transcript.txt"
        output.write_text(text + "\n" if text else "", encoding="utf-8")
        output.replace(txt)
