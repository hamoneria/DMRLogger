"""Generate playback audio and, independently, lossless speech input."""
from __future__ import annotations

import os
import subprocess
import tempfile
import wave
from pathlib import Path


def playback_decoder(classic: Path) -> Path:
    mode = os.getenv("BM_PLAYBACK_DECODER", "auto").lower()
    neo = classic.with_name("dmr_ambe33_to_wav_neo")
    if mode == "auto":
        return neo if classic.name == "dmr_ambe33_to_wav" and os.access(neo, os.X_OK) else classic
    if mode == "mbelib":
        return classic
    if mode == "neo":
        return neo
    raise ValueError("BM_PLAYBACK_DECODER must be auto, mbelib or neo")


def decode(decoder: Path, ambe: Path, wav: Path, gaps: list) -> None:
    """Insert silence at missing burst positions without altering received AMBE."""
    with tempfile.TemporaryDirectory(dir=wav.parent) as tmp:
        raw = Path(tmp) / "raw.wav"
        subprocess.run([str(decoder.resolve()), str(ambe), str(raw)], check=True)
        if not gaps:
            raw.replace(wav)
            return
        padded = Path(tmp) / "padded.wav"
        with wave.open(str(raw), "rb") as src, wave.open(str(padded), "wb") as dst:
            if (src.getnchannels(), src.getsampwidth(), src.getframerate()) != (1, 2, 8000):
                raise ValueError("Expected 8 kHz mono PCM16")
            dst.setparams(src.getparams())
            pos = 0
            for index, count in gaps:
                stop = index * 480
                if not pos < stop < src.getnframes() or not 1 <= count <= 10:
                    raise ValueError("Invalid voice gap")
                dst.writeframesraw(src.readframes(stop - pos))
                dst.writeframesraw(bytes(count * 480 * 2))
                pos = stop
            dst.writeframesraw(src.readframes(src.getnframes() - pos))
        padded.replace(wav)


def prepare_audio(meta: dict, base: Path, classic: Path) -> tuple[Path, Path, bool]:
    ambe = Path(meta.get("ambe33_path") or base.with_suffix(".ambe33"))
    wav, mp3 = base.with_suffix(".wav"), base.with_suffix(".mp3")
    decoder = playback_decoder(classic)
    profile = "float-v1:" + decoder.name
    changed = (meta.get("audio_profile") != profile or not wav.is_file()
               or wav.stat().st_mtime_ns < ambe.stat().st_mtime_ns)
    if changed:
        decode(decoder, ambe, wav, meta.get("voice_gaps", []))
    if changed or not mp3.is_file() or mp3.stat().st_mtime_ns < wav.stat().st_mtime_ns:
        with tempfile.TemporaryDirectory(dir=base.parent) as tmp:
            output = Path(tmp) / "post.mp3"
            subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-i", str(wav),
                            "-ar", "16000", "-ac", "1", "-codec:a", "libmp3lame",
                            "-b:a", "48k", str(output)], check=True)
            output.replace(mp3)
        changed = True
    meta.update(audio_profile=profile, wav_path=str(wav), mp3_path=str(mp3))
    return wav, mp3, changed
