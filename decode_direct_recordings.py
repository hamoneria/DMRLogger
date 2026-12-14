#!/usr/bin/env python3
# /// script
# dependencies = ["faster-whisper>=1.1.0"]
# ///
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

from dmr_audio import prepare_audio
from dmr_speech import recognize, save_transcript

APP_DIR = Path(os.getenv("BM_APP_DIR", Path(__file__).resolve().parent))
DEFAULT_RECORDINGS_DIR = Path(os.getenv("BM_RECORDINGS_DIR", APP_DIR / "recordings"))
DEFAULT_DECODER = Path(os.getenv("BM_AMBE_DECODER", APP_DIR / "dmr_ambe33_to_wav"))


def load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def save_json(path: Path, data: dict) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def process(meta_path: Path, args: argparse.Namespace) -> bool:
    meta = load_json(meta_path)
    base = meta_path.with_suffix("")
    ambe = Path(meta.get("ambe33_path") or base.with_suffix(".ambe33"))
    transcript = base.with_suffix(".txt")

    if float(meta.get("approx_audio_seconds") or 0) < args.min_duration:
        return False
    if not ambe.exists():
        print(f"[missing] {ambe}", flush=True)
        return False
    wav, mp3, changed = prepare_audio(meta, base, args.decoder)
    profile = [args.model, args.language, os.getenv("BM_TRANSCRIBE_PROVIDER", "faster-whisper")]
    if args.transcribe and (changed or not transcript.is_file() or
                            transcript.stat().st_mtime_ns < wav.stat().st_mtime_ns or
                            meta.get("transcription_profile") != profile):
        text = recognize(meta, wav, args.decoder, args.model, args.language)
        save_transcript(transcript, text)
        meta.update(transcript_text=text, transcription_profile=profile)
        changed = True
    if transcript.exists():
        meta["transcript_path"] = str(transcript)
    save_json(meta_path, meta)
    print(f"[ok] {meta_path} -> {mp3}", flush=True)
    return changed


def main() -> int:
    p = argparse.ArgumentParser(description="Decode/transcribe direct BrandMeister HBP recordings")
    p.add_argument("--recordings-dir", type=Path, default=DEFAULT_RECORDINGS_DIR)
    p.add_argument("--decoder", type=Path, default=DEFAULT_DECODER)
    p.add_argument("--model", default=os.getenv("BM_WHISPER_MODEL") or os.getenv("WHISPER_MODEL", "base"))
    p.add_argument("--language", default=os.getenv("BM_TRANSCRIBE_LANGUAGE") or "ru",
                   help="Speech language code or auto")
    p.add_argument("--min-duration", type=float, default=3.0)
    p.add_argument("--transcribe", action="store_true")
    p.add_argument("--limit", type=int, default=10)
    args = p.parse_args()
    count = 0
    for meta_path in sorted(args.recordings_dir.rglob("*.json")):
        if count >= args.limit:
            break
        if process(meta_path, args):
            count += 1
    print(f"done changed={count}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
