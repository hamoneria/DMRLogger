"""Synthetic traffic only. No RF, account, model download or delivery required."""
import argparse
import datetime as dt
import json
from pathlib import Path
import struct
import subprocess
import sys
import types
import wave
from concurrent.futures import ThreadPoolExecutor

import pytest

import bm_hbp_recorder as recorder
import dmr_audio as audio
import dmr_speech as speech
import post_direct_recordings_telegram as poster

ROOT = Path(__file__).resolve().parents[1]


def packet(seq, flags, size=55):
    raw = bytearray(size)
    raw[:4] = b"DMRD"
    raw[4], raw[15] = seq, flags
    raw[20:53] = bytes([seq]) * 33
    return bytes(raw)


def capture(tmp_path, packets):
    base = tmp_path / "call"
    rec = recorder.StreamRec(1, 2, 3, 1, 4, dt.datetime.now(dt.timezone.utc), 0,
                             base, base.with_suffix(".dmrd").open("wb"),
                             base.with_suffix(".ambe33").open("wb"))
    for data in packets:
        rec.add(data, recorder.parse_dmrd(data))
    return rec.close("test")


@pytest.mark.parametrize("size", [53, 55])
def test_voice_sync_is_audio(tmp_path, size):
    packets = [packet(i, flag, size) for i, flag in enumerate([0x21, 0x10, 1, 2, 3, 4, 5, 0x22])]
    meta = capture(tmp_path, packets)
    assert Path(meta["raw_dmrd_path"]).read_bytes() == b"".join(packets)
    assert Path(meta["ambe33_path"]).read_bytes() == b"".join(p[20:53] for p in packets[1:7])
    assert meta["voice_sync_frames"] == 1
    assert meta["voice_frames"] == 6 and meta["approx_audio_seconds"] == .36
    assert meta["header_frames"] == meta["terminator_frames"] == 1
    assert meta["data_sync_frames"] == 2
    assert not recorder.is_terminator(recorder.parse_dmrd(packet(1, 0x12)))
    assert recorder.is_terminator(recorder.parse_dmrd(packets[-1]))


def test_wrap_duplicate_late_and_lost(tmp_path, monkeypatch):
    packets = [packet(i, 1) for i in [255, 0, 0, 2, 1, 3]]
    meta = capture(tmp_path, packets)
    assert meta["voice_gaps"] == [(2, 1)]
    assert meta["duplicate_or_late_frames"] == 2
    assert meta["voice_frames"] == 4 and meta["approx_audio_seconds"] == .30

    def fake_decode(args, check):
        with wave.open(args[-1], "wb") as w:
            w.setparams((1, 2, 8000, 0, "NONE", "NONE"))
            w.writeframes(b"\x01\x00" * 480 * 4)

    monkeypatch.setattr(audio.subprocess, "run", fake_decode)
    wav = tmp_path / "call.wav"
    audio.decode(tmp_path / "decoder", Path(meta["ambe33_path"]), wav, meta["voice_gaps"])
    with wave.open(str(wav)) as w:
        assert w.getnframes() == 2400
        assert w.readframes(960) == b"\x01\x00" * 960
        assert w.readframes(480) == bytes(960)
        assert w.readframes(960) == b"\x01\x00" * 960


@pytest.mark.parametrize("name", ["dmr_ambe33_to_wav", "dmr_ambe33_to_wav_neo"])
def test_native_decoders(tmp_path, name):
    binary = ROOT / name
    if not binary.exists():
        pytest.skip("Build decoder first")
    source, output = tmp_path / "test.ambe33", tmp_path / "test.wav"
    source.write_bytes(bytes(range(198)))
    subprocess.run([binary, source, output], check=True)
    with wave.open(str(output)) as w:
        assert (w.getframerate(), w.getnchannels(), w.getnframes()) == (8000, 1, 2880)
        pcm = struct.unpack("<2880h", w.readframes(2880))
        assert max(map(abs, pcm)) <= 28000
    valid = output.read_bytes()
    source.write_bytes(bytes(34))
    assert subprocess.run([binary, source, output]).returncode != 0
    assert output.read_bytes() == valid


def test_languages_and_model_lifetime(monkeypatch, tmp_path):
    monkeypatch.setenv("BM_TRANSCRIBE_LANGUAGE", "it")
    cfg = {"posting": {"language": "en"}, "transcription_language": "de",
           "peers": [{"groups": [{"tg": 1, "slot": 1, "transcription_language": "ja"},
                                 {"tg": 2, "slot": 1}]}]}
    _, routes = poster.parse_routes_config(cfg)
    assert poster.route_language(routes[1, 1]) == "en"
    assert speech.speech_language(routes[1, 1], "en") == "ja"
    assert speech.speech_language(routes[2, 1], "en") == "de"
    assert speech.speech_language({}, "en") == "it"
    monkeypatch.delenv("BM_TRANSCRIBE_LANGUAGE")
    assert speech.speech_language({}, "en") == "en"
    calls = []

    class Model:
        supported_languages = ["ja", "de"]

        def __init__(self, name, **kwargs):
            calls.append(name)

        def transcribe(self, filename, **kwargs):
            assert filename.endswith(".wav")
            calls.append(kwargs["language"])
            return [types.SimpleNamespace(text="ok")], None

    monkeypatch.setitem(sys.modules, "faster_whisper", types.SimpleNamespace(WhisperModel=Model))
    monkeypatch.setenv("BM_TRANSCRIBE_PROVIDER", "faster-whisper")
    speech.whisper_model.cache_clear()
    try:
        for lang in ["ja", "de", "auto"]:
            assert speech.transcribe(tmp_path / "a.wav", "base", lang) == "ok"
        with pytest.raises(ValueError):
            speech.transcribe(tmp_path / "a.wav", "base", "invalid")
        assert calls == ["base", "ja", "de", None]
    finally:
        speech.whisper_model.cache_clear()


@pytest.mark.parametrize("responses,expected", [
    (["normal speech"], "normal speech"),
    (["abc " * 20, "recovered"], "recovered"),
    (["", "あいうえお" * 10], ""),
    (["R-1, " * 20, ""], ""),
])
def test_bounded_retry(monkeypatch, tmp_path, responses, expected):
    monkeypatch.setenv("BM_PLAYBACK_DECODER", "neo")
    monkeypatch.setattr(speech, "decode", lambda *_: None)
    paths = []

    def fake(path, *args):
        paths.append(path)
        return responses[len(paths) - 1]

    monkeypatch.setattr(speech, "transcribe", fake)
    wav = tmp_path / "post.wav"
    assert speech.recognize({}, wav, tmp_path / "classic", "base", "auto") == expected
    assert len(paths) == len(responses)
    assert paths[0] != wav and paths[0].suffix == ".wav"
    if len(paths) > 1:
        assert paths[-1] == wav


@pytest.fixture
def pipeline(monkeypatch, tmp_path):
    recs = tmp_path / "records"
    recs.mkdir()
    args = argparse.Namespace(recordings_dir=recs, state_file=tmp_path / "state.json",
                              chat_id="test", tg=1, transcribe=True, model="base",
                              decoder=tmp_path / "decoder", min_duration=3, heartbeat_file=None,
                              once=True, max_per_loop=2, poll=.02)
    path = recs / "call.json"
    poster.save_json(path, {"talkgroup": 1, "slot": 1, "approx_audio_seconds": 5})
    calls = []
    route = {"tg": 1, "slot": 1, "message_thread_id": 7, "transcription_language": "de"}
    monkeypatch.setattr(poster, "enrich_radioid", lambda meta, state: meta)
    monkeypatch.setattr(poster, "ensure_media", lambda p, a: (
        poster.load_json(p), p.with_suffix(".mp3"), p.with_suffix(".txt")))

    def send(token, method, fields, files=None):
        calls.append((method, fields))
        return {"message_id": len(calls)}

    def speech_job(meta, wav, decoder, model, language):
        assert language == "de"
        assert calls[0][0] == "sendAudio"
        assert poster.load_json(args.state_file)[str(path)]["transcript_status"] == "pending"
        return "example"

    monkeypatch.setattr(poster, "tg_api", send)
    monkeypatch.setattr(poster, "recognize", speech_job)
    return path, args, {(1, 1): route}, calls


def test_audio_first_and_reply_once(pipeline):
    path, args, routes, calls = pipeline
    with ThreadPoolExecutor(max_workers=1) as pool:
        for _ in range(2):
            poster.run_poster(args, "fake", routes, {}, {}, pool)
    assert [m for m, fields in calls] == ["sendAudio", "sendMessage"]
    assert calls[1][1]["message_thread_id"] == 7
    assert calls[1][1]["reply_to_message_id"] == 1
    assert path.with_suffix(".txt").read_text().strip() == "example"


@pytest.mark.parametrize("public", [False, True])
def test_pending_after_restart(pipeline, public):
    path, args, routes, calls = pipeline
    state = {}
    with ThreadPoolExecutor(max_workers=1) as pool:
        poster.process_one(path, args, state, "", routes, {}, {"send_transcript": public}, pool, {})
    # Simulate losing the in-memory job after posting the audio.
    state = poster.load_json(args.state_file)
    poster.process_one(path, args, state, "", routes, {}, {"send_transcript": True})
    assert path.with_suffix(".txt").read_text().strip() == "example"
    assert [m for m, fields in calls] == ["sendAudio"] + (["sendMessage"] if public else [])


def test_empty_result_does_not_post_or_loop(pipeline, monkeypatch):
    path, args, routes, calls = pipeline
    state = {}
    monkeypatch.setattr(poster, "recognize", lambda *_: "")
    assert poster.process_one(path, args, state, "", routes)
    assert not poster.process_one(path, args, state, "", routes)
    assert path.with_suffix(".txt").read_bytes() == b""
    assert [m for m, fields in calls] == ["sendAudio"]


def test_local_destination_never_publishes(pipeline, monkeypatch):
    path, args, routes, calls = pipeline
    routes[1, 1]["destination"] = {"type": "none"}
    monkeypatch.setattr(poster, "recognize", lambda *_: "saved locally")
    monkeypatch.setattr(poster, "enrich_radioid", lambda *_: pytest.fail("unexpected network lookup"))
    poster.process_one(path, args, {}, "", routes)
    assert not calls
    assert path.with_suffix(".txt").read_text().strip() == "saved locally"


def test_private_pending_never_redirects(pipeline, monkeypatch):
    path, args, routes, calls = pipeline
    state = {str(path): {"audio_message_id": 41, "transcript_status": "pending",
                         "chat_id": "different", "publish_transcript": True}}
    monkeypatch.setattr(poster, "recognize", lambda *_: "private")
    poster.process_one(path, args, state, "", routes)
    assert not calls
    assert path.with_suffix(".txt").is_file()


def test_retry_text_without_resending_audio_or_running_model(pipeline, monkeypatch):
    path, args, routes, calls = pipeline
    state = {}
    api = poster.tg_api

    def fake(token, method, fields, files=None):
        if method == "sendMessage":
            raise RuntimeError("offline")
        return api(token, method, fields, files)

    monkeypatch.setattr(poster, "tg_api", fake)
    with pytest.raises(RuntimeError):
        poster.process_one(path, args, state, "", routes)
    assert state[str(path)]["transcript_status"] == "ready"
    monkeypatch.setattr(poster, "tg_api", api)
    monkeypatch.setattr(poster, "recognize", lambda *_: pytest.fail("duplicate recognition"))
    poster.process_one(path, args, poster.read_state(args.state_file), "", routes)
    assert [m for m, fields in calls] == ["sendAudio", "sendMessage"]


def test_invalid_state_does_not_reset_deliveries(tmp_path):
    state = tmp_path / "state.json"
    state.write_text("{", encoding="utf-8")
    with pytest.raises(json.JSONDecodeError):
        poster.read_state(state)


def test_local_recognizer_invoked_without_shell(tmp_path, monkeypatch):
    monkeypatch.setenv("BM_TRANSCRIBE_PROVIDER", "local-command")
    monkeypatch.setenv("BM_TRANSCRIBE_COMMAND", "/opt/bin/recognizer")
    wav = tmp_path / "example input.wav"

    def fake(command, **kwargs):
        assert command == ["/opt/bin/recognizer", str(wav), "auto", "local"]
        assert not kwargs.get("shell")
        return types.SimpleNamespace(stdout="hello\n")

    monkeypatch.setattr(speech.subprocess, "run", fake)
    assert speech.transcribe(wav, "local", "auto") == "hello"


def test_audio_only_does_not_load_model(pipeline, monkeypatch):
    path, args, routes, calls = pipeline
    args.transcribe = False
    monkeypatch.setattr(poster, "recognize", lambda *_: pytest.fail("unexpected recognition"))
    state = {}
    assert poster.process_one(path, args, state, "", routes)
    assert not poster.process_one(path, args, state, "", routes)
    assert not path.with_suffix(".txt").exists()
    assert [m for m, fields in calls] == ["sendAudio"]
