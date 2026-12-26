"""Integration tests: real FFmpeg, stub animation backend (no GPU, no weights, no network).

Covers requirements 5.1-5.4, 6.1-6.5, 7.3, 7.5, 9.3, 9.4.
"""
import importlib.util
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

pytest.importorskip("PIL")
from PIL import Image  # noqa: E402

_spec = importlib.util.spec_from_file_location("record_meu_integration", ROOT / "record-meu.py")
rm = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(rm)

from speaker_ai import cache as ai_cache  # noqa: E402
from speaker_ai import registry  # noqa: E402
from speaker_ai import sadtalker as ai_sadtalker  # noqa: E402
from speaker_ai.base import AnimationBackend  # noqa: E402

FFMPEG = rm.find_ffmpeg()
pytestmark = pytest.mark.skipif(FFMPEG is None, reason="FFmpeg is not installed")

VIDEO_W, VIDEO_H, VIDEO_LEN = 640, 360, 3
CLIP_W, CLIP_H = 320, 240


def ff(*args):
    subprocess.run([FFMPEG, "-hide_banner", "-loglevel", "error", "-y", *map(str, args)],
                   check=True)


def info(path):
    """(duration in s, has_audio, has_video) read from `ffmpeg -i`."""
    err = subprocess.run([FFMPEG, "-hide_banner", "-i", str(path)],
                         capture_output=True, text=True).stderr
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", err)
    dur = int(m[1]) * 3600 + int(m[2]) * 60 + float(m[3])
    return dur, "Audio:" in err, "Video:" in err


def max_volume(path, start, length):
    err = subprocess.run([FFMPEG, "-hide_banner", "-ss", str(start), "-t", str(length),
                          "-i", str(path), "-af", "volumedetect", "-f", "null", "-"],
                         capture_output=True, text=True).stderr
    m = re.search(r"max_volume:\s*(-?[\d.]+|-inf) dB", err)
    return float("-inf") if m is None or m[1] == "-inf" else float(m[1])


@pytest.fixture(scope="module")
def assets(tmp_path_factory):
    d = tmp_path_factory.mktemp("assets")
    base = d / "base.mp4"
    ff("-f", "lavfi", "-i", f"testsrc=size={VIDEO_W}x{VIDEO_H}:rate=25:duration={VIDEO_LEN}",
       "-f", "lavfi", "-i", f"sine=frequency=440:duration={VIDEO_LEN}",
       "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", base)
    clip = d / "clip.mp4"  # shorter than the video, with its own audio (must be dropped)
    ff("-f", "lavfi", "-i", f"testsrc2=size={CLIP_W}x{CLIP_H}:rate=25:duration=1",
       "-f", "lavfi", "-i", "sine=frequency=700:duration=1",
       "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", clip)
    narration = d / "narration.wav"  # 300 Hz from 1.0 s on
    ff("-f", "lavfi", "-i", "sine=frequency=300:duration=1", "-af", "adelay=1000|1000,apad",
       "-t", VIDEO_LEN, narration)
    tone = d / "tone300.wav"
    ff("-f", "lavfi", "-i", "sine=frequency=300:duration=1", tone)
    music = d / "music1000.wav"
    ff("-f", "lavfi", "-i", f"sine=frequency=1000:duration={VIDEO_LEN}", music)
    photo = d / "photos" / "p.png"
    photo.parent.mkdir()
    Image.new("RGB", (200, 300), (180, 120, 90)).save(photo)
    return dict(dir=d, base=base, clip=clip, narration=narration, tone=tone,
                music=music, photos=photo.parent)


class Stub(AnimationBackend):
    name = "stub_it"
    license_info = {}
    calls = []
    received = []   # copies of the audio handed to animate
    workdirs = []
    clip_src = None
    fail = None
    keep_dir = None

    @classmethod
    def is_available(cls, out):
        return True, ""

    def animate(self, photo, audio, params, device, workdir, progress, out):
        Stub.calls.append((Path(photo), Path(audio), device))
        Stub.workdirs.append(Path(workdir))
        keep = Stub.keep_dir / f"received_{len(Stub.calls)}.wav"
        shutil.copyfile(audio, keep)
        Stub.received.append(keep)
        if Stub.fail:
            raise Stub.fail
        clip = Path(workdir) / "clip.mp4"
        shutil.copyfile(Stub.clip_src, clip)
        return clip


@pytest.fixture
def env(assets, tmp_path, monkeypatch):
    Stub.calls, Stub.received, Stub.workdirs, Stub.fail = [], [], [], None
    Stub.clip_src = assets["clip"]
    Stub.keep_dir = tmp_path / "received"
    Stub.keep_dir.mkdir()
    monkeypatch.setitem(registry.REGISTRY, "stub_it", Stub)
    monkeypatch.setattr(ai_cache, "CACHE_DIR", tmp_path / "cache")
    monkeypatch.setattr(rm, "VIDEO_DIR", tmp_path)
    work = tmp_path / "work"
    work.mkdir()
    return dict(assets, work=work, cache=tmp_path / "cache", tmp=tmp_path)


def make_out(env, **extra):
    out = rm.normalize({})["output"]
    out.update(speaker=True, speaker_engine="ai", speaker_ai_backend="stub_it",
               speaker_ai_device="cpu", speaker_ai_cache=False,
               speaker_folder=str(env["photos"]), speaker_photo="p.png")
    out.update(extra)
    return out


def run_speaker(env, out, tag="r"):
    """Run add_speaker on a fresh copy of the base MP4 and narration. Returns the MP4."""
    d = env["work"] / tag
    d.mkdir()
    mp4, wav = d / "v.mp4", d / "v_narration.wav"
    shutil.copyfile(env["base"], mp4)
    shutil.copyfile(env["narration"], wav)
    rm.add_speaker(FFMPEG, mp4, out, wav)
    return mp4, wav


def leftovers(mp4):
    d = mp4.parent
    return sorted(p.name for p in d.iterdir())


# ---- 6.3, 6.4, 9.4 ----------------------------------------------------------
def test_output_keeps_duration_and_audio_and_cleans_up(env):
    mp4, wav = run_speaker(env, make_out(env))
    assert len(Stub.calls) == 1  # the clip came from the backend, not the fallback
    dur, has_audio, has_video = info(mp4)
    assert abs(dur - VIDEO_LEN) < 0.15
    assert has_audio and has_video
    assert leftovers(mp4) == ["v.mp4"]  # no _talking, _speaker.mp4 or narration wav
    assert not wav.exists()
    assert not Stub.workdirs[0].exists()


def test_failing_backend_keeps_video_and_cleans_up(env):
    Stub.fail = RuntimeError("boom")
    mp4, _ = run_speaker(env, make_out(env))
    dur, has_audio, _ = info(mp4)
    assert abs(dur - VIDEO_LEN) < 0.15 and has_audio
    assert leftovers(mp4) == ["v.mp4"]
    assert not Stub.workdirs[0].exists()


# ---- 6.1, 6.2 ---------------------------------------------------------------
@pytest.mark.parametrize("position,size,margin", [("bottom-right", 18, 20),
                                                  ("top-left", 25, 10)])
def test_geometry_arguments_match_overlay_geometry(env, monkeypatch, position, size, margin):
    seen = []
    real = subprocess.run

    def spy(cmd, *a, **k):
        if "-filter_complex" in cmd:
            seen.append(cmd[cmd.index("-filter_complex") + 1])
        return real(cmd, *a, **k)

    monkeypatch.setattr(rm.subprocess, "run", spy)
    run_speaker(env, make_out(env, speaker_position=position, speaker_size=size,
                              speaker_margin=margin))
    fc = next(s for s in seen if s.startswith("[1:v]scale="))
    x, y, w, h = rm.overlay_geometry(position, float(size), margin,
                                     VIDEO_W, VIDEO_H, CLIP_W, CLIP_H)
    w, h = w - w % 2, h - h % 2
    assert f"scale={w}:{h}," in fc
    assert f"drawbox=0:0:{w}:{h}:color=white:t=2" in fc
    assert f"overlay={x}:{y}:eof_action=repeat" in fc


# ---- 7.3, 7.5 ---------------------------------------------------------------
def test_cache_hit_skips_backend(env):
    out = make_out(env, speaker_ai_cache=True)
    run_speaker(env, out, "first")
    assert len(Stub.calls) == 1
    assert list(env["cache"].glob("*.mp4"))
    mp4, _ = run_speaker(env, out, "second")
    assert len(Stub.calls) == 1  # served from the cache
    dur, has_audio, _ = info(mp4)
    assert abs(dur - VIDEO_LEN) < 0.15 and has_audio


def test_cache_disabled_bypasses_cache(env):
    out = make_out(env, speaker_ai_cache=False)
    run_speaker(env, out, "first")
    run_speaker(env, out, "second")
    assert len(Stub.calls) == 2
    assert not env["cache"].exists() or not list(env["cache"].iterdir())


def test_cache_disabled_ignores_existing_entry(env):
    run_speaker(env, make_out(env, speaker_ai_cache=True), "warm")
    assert len(Stub.calls) == 1
    run_speaker(env, make_out(env, speaker_ai_cache=False), "cold")
    assert len(Stub.calls) == 2


# ---- 9.3 --------------------------------------------------------------------
def test_timeout_falls_back_and_keeps_video(env, monkeypatch, capsys):
    sad = env["tmp"] / "sad"
    sad.mkdir()
    (sad / "inference.py").write_text("import time\ntime.sleep(60)\n")
    monkeypatch.setattr(ai_sadtalker, "_timeout_seconds", lambda out: 2.0)
    out = make_out(env, speaker_ai_backend="sadtalker", speaker_ai_path=str(sad))
    t0 = time.monotonic()
    mp4, _ = run_speaker(env, out)
    assert time.monotonic() - t0 < 40
    dur, has_audio, _ = info(mp4)
    assert abs(dur - VIDEO_LEN) < 0.15 and has_audio
    text = capsys.readouterr().out
    assert "falling back to the moving photo" in text
    assert leftovers(mp4) == ["v.mp4"]


# ---- convert: 5.1-5.4, 6.5 --------------------------------------------------
class Cuts(list):
    cues = [object()]


def run_convert(env, tag, speaker, gif, monkeypatch, events=None):
    d = env["tmp"] / tag
    d.mkdir()
    raw = d / "raw.mp4"
    shutil.copyfile(env["base"], raw)
    monkeypatch.setattr(rm, "synthesize_cues",
                        lambda cues, out, folder: [(1.0, env["tone"])])
    out = make_out(env, speaker=speaker, mp4=True, gif=gif, gif_width=160,
                   music=str(env["music"]), delete_raw=False)
    if events is not None:
        for fn in ("add_audio", "add_speaker"):
            real = getattr(rm, fn)

            def wrapper(*a, _real=real, _fn=fn, **k):
                events.append(_fn + ":start")
                try:
                    return _real(*a, **k)
                finally:
                    events.append(_fn + ":end")

            monkeypatch.setattr(rm, fn, wrapper)
    rm.convert(raw, Cuts(), out, str(d / "vid"))
    return d


def test_convert_hook_order_and_narration_only_audio(env, monkeypatch):
    events, gif_existed = [], []
    real_animate = Stub.animate

    def animate(self, *a, **k):
        events.append("animate")
        gif_existed.append((env["tmp"] / "c1" / "vid.gif").exists())
        return real_animate(self, *a, **k)

    monkeypatch.setattr(Stub, "animate", animate)
    d = run_convert(env, "c1", True, True, monkeypatch, events)
    assert events == ["add_audio:start", "add_audio:end", "add_speaker:start",
                      "animate", "add_speaker:end"]
    assert gif_existed == [False]          # GIF is exported after the speaker step
    assert (d / "vid.gif").is_file()

    # the backend got the narration alone: silent before the cue, no 1 kHz music
    assert len(Stub.received) == 1
    wav = Stub.received[0]
    assert Stub.calls[0][1].name == "vid_narration.wav"
    dur, _, _ = info(wav)
    assert abs(dur - VIDEO_LEN) < 0.15
    assert max_volume(wav, 0, 0.8) < -60
    assert max_volume(wav, 1.2, 0.6) > -40

    # the final MP4 keeps its duration and its (mixed) audio; temp files are gone
    mdur, has_audio, _ = info(d / "vid.mp4")
    assert abs(mdur - VIDEO_LEN) < 0.15 and has_audio
    assert max_volume(d / "vid.mp4", 0, 0.8) > -50  # music is present in the mix
    assert sorted(p.name for p in d.iterdir()) == ["raw.mp4", "vid.gif", "vid.mp4"]
    assert not Stub.workdirs[0].exists()


def test_gif_export_is_unchanged_by_the_speaker(env, monkeypatch):
    with_ai = run_convert(env, "g1", True, True, monkeypatch)
    assert len(Stub.calls) == 1
    without = run_convert(env, "g2", False, True, monkeypatch)
    assert len(Stub.calls) == 1
    assert (with_ai / "vid.gif").read_bytes() == (without / "vid.gif").read_bytes()
