import copy
import importlib.util
from pathlib import Path

from hypothesis import given, settings, strategies as st

ROOT = Path(__file__).resolve().parent.parent
if "record_meu" not in globals():
    _spec = importlib.util.spec_from_file_location("record_meu", ROOT / "record-meu.py")
    record_meu = importlib.util.module_from_spec(_spec)
    _spec.loader.exec_module(record_meu)

from speaker_ai.base import EXPRESSION_MAX, EXPRESSION_MIN, ai_params

AI_FIELDS = [f for f in record_meu.OUTPUT_FIELDS if f.key.startswith("speaker_ai_")]
AI_DEFAULTS = {f.key: f.default for f in AI_FIELDS}

_values = st.one_of(st.text(max_size=20), st.integers(-1000, 1000),
                    st.floats(allow_nan=False, allow_infinity=False), st.booleans())


@st.composite
def partial_ai_output(draw):
    """Output_Section lacking some or all speaker_ai_* keys."""
    keys = draw(st.lists(st.sampled_from(sorted(AI_DEFAULTS)), unique=True))
    out = {k: draw(_values) for k in keys}
    if draw(st.booleans()):
        out["width"] = draw(st.integers(320, 3840))  # unrelated key must survive
    return out


# Feature: ai-animated-speaker-photo, Property 1: Normalization keeps values and fills defaults
# **Validates: Requirements 1.3, 1.6**
@settings(max_examples=100, deadline=None)
@given(out=partial_ai_output())
def test_property_1_normalize_keeps_values_and_fills_defaults(out):
    original = copy.deepcopy(out)
    first = record_meu.normalize({"output": copy.deepcopy(out)})["output"]
    for key, default in AI_DEFAULTS.items():
        assert key in first
        expected = original[key] if key in original else default
        assert first[key] == expected
    for key, value in original.items():
        assert first[key] == value
    second = record_meu.normalize({"output": copy.deepcopy(first)})["output"]
    assert second == first


# Feature: ai-animated-speaker-photo, Property 1 (ai_params clamping)
# **Validates: Requirements 1.3, 1.6**
@settings(max_examples=100, deadline=None)
@given(x=st.floats(allow_nan=False, allow_infinity=False))
def test_property_1_expression_scale_clamped_and_kept_in_range(x):
    scale = ai_params({"speaker_ai_expression_scale": x}).expression_scale
    assert EXPRESSION_MIN <= scale <= EXPRESSION_MAX
    if EXPRESSION_MIN <= x <= EXPRESSION_MAX:
        assert scale == x


# --- Property 2 -------------------------------------------------------------
import pytest
import speaker_ai
from hypothesis import HealthCheck
from speaker_ai import registry as _registry
from speaker_ai.base import AnimationBackend

_REGISTERED = ["fake_a", "fake_b", "fake_c"]


def _make_fake(name):
    return type("Fake_" + name, (AnimationBackend,), {
        "name": name, "license_info": {},
        "is_available": classmethod(lambda c, out: (True, "")),
        "animate": lambda self, *a, **k: None})


# Feature: ai-animated-speaker-photo, Property 2: Unknown backend names resolve to nothing
# **Validates: Requirements 2.1, 2.3**
@settings(max_examples=100, deadline=None)
@given(name=st.text(max_size=30), pick=st.sampled_from(_REGISTERED))
def test_property_2_get_backend_unknown_none_registered_class(name, pick):
    saved = dict(_registry.REGISTRY)
    try:
        classes = {n: _registry.register(_make_fake(n)) for n in _REGISTERED}
        assert _registry.get_backend(pick) is classes[pick]
        if name not in _registry.REGISTRY:
            assert _registry.get_backend(name) is None
    finally:
        _registry.REGISTRY.clear()
        _registry.REGISTRY.update(saved)


@settings(max_examples=100, deadline=None,
          suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(name=st.text(max_size=30))
def test_property_2_generate_ai_clip_unknown_backend_returns_none(name, tmp_path):
    if name in _registry.REGISTRY:
        return
    out = {"speaker_ai_backend": name}
    res = speaker_ai.generate_ai_clip("ffmpeg", tmp_path / "p.jpg", tmp_path / "a.wav",
                                      out, tmp_path)
    assert res is None


# --- Property 3 -------------------------------------------------------------
from speaker_ai.device import resolve_device


# Feature: ai-animated-speaker-photo, Property 3: Device resolution is safe
# **Validates: Requirements 4.2, 4.3, 4.4**
@settings(max_examples=100, deadline=None)
@given(requested=st.sampled_from(["auto", "cpu", "cuda", "remote"]), cuda_ok=st.booleans())
def test_property_3_device_resolution_is_safe(requested, cuda_ok):
    device, warning = resolve_device(requested, cuda_ok)
    assert device in ("cpu", "cuda", "remote")
    if not cuda_ok:
        assert device != "cuda"
    if requested == "auto":
        assert device == ("cuda" if cuda_ok else "cpu")
    if requested == "cuda" and not cuda_ok:
        assert warning


# --- Property 4 -------------------------------------------------------------
import dataclasses
import tempfile
from speaker_ai.base import AnimationParams
from speaker_ai.cache import cache_key


@st.composite
def animation_params(draw):
    return AnimationParams(
        backend=draw(st.sampled_from(["sadtalker", "other", "x"])),
        preprocess=draw(st.sampled_from(["crop", "resize", "full", "extcrop", "extfull"])),
        still=draw(st.booleans()),
        expression_scale=draw(st.floats(0.0, 3.0, allow_nan=False)),
        pose_style=draw(st.integers(0, 45)),
        resolution=draw(st.sampled_from([256, 512])),
    )


def _key_for(photo: bytes, audio: bytes, params) -> str:
    with tempfile.TemporaryDirectory() as d:
        p, a = Path(d) / "p.bin", Path(d) / "a.bin"
        p.write_bytes(photo)
        a.write_bytes(audio)
        return cache_key(p, a, params)


def _changed(field, value):
    if field == "backend":
        return value + "_x"
    if field == "preprocess":
        return "crop" if value != "crop" else "full"
    if field == "still":
        return not value
    if field == "expression_scale":
        return value + 1.0
    if field == "pose_style":
        return value + 1
    return 256 if value != 256 else 512


# Feature: ai-animated-speaker-photo, Property 4: Cache key identifies inputs
# **Validates: Requirements 7.1, 7.2**
@settings(max_examples=100, deadline=None)
@given(photo=st.binary(max_size=200), audio=st.binary(max_size=200),
       params=animation_params(), other=st.binary(min_size=1, max_size=200),
       field=st.sampled_from([f.name for f in dataclasses.fields(AnimationParams)]),
       device=st.sampled_from(["auto", "cpu", "cuda", "remote"]),
       path=st.text(max_size=10), url=st.text(max_size=10),
       token=st.text(max_size=10), timeout=st.integers(-5, 500))
def test_property_4_cache_key_identifies_inputs(photo, audio, params, other, field,
                                                device, path, url, token, timeout):
    key = _key_for(photo, audio, params)
    assert key == _key_for(photo, audio, params)  # deterministic
    # different photo / audio bytes
    assert _key_for(photo + other, audio, params) != key
    assert _key_for(photo, audio + other, params) != key
    # any Model_Parameters field (including backend)
    changed = dataclasses.replace(params, **{field: _changed(field, getattr(params, field))})
    assert _key_for(photo, audio, changed) != key
    # device, path, remote_url, token_env, timeout_min do not affect the key
    base = {"speaker_ai_expression_scale": params.expression_scale,
            "speaker_ai_pose_style": params.pose_style,
            "speaker_ai_still": params.still,
            "speaker_ai_preprocess": params.preprocess,
            "speaker_ai_resolution": str(params.resolution),
            "speaker_ai_backend": params.backend}
    noisy = dict(base, speaker_ai_device=device, speaker_ai_path=path,
                 speaker_ai_remote_url=url, speaker_ai_remote_token_env=token,
                 speaker_ai_timeout_min=timeout)
    assert (_key_for(photo, audio, ai_params(noisy))
            == _key_for(photo, audio, ai_params(base)))


# --- Property 5 -------------------------------------------------------------
from speaker_ai.cache import lookup as cache_lookup, store as cache_store


def _probe_nonempty(path: Path) -> bool:
    """Injected probe: no FFmpeg needed; valid means readable and non-empty."""
    try:
        return path.stat().st_size > 0
    except OSError:
        return False


# Feature: ai-animated-speaker-photo, Property 5: Cache round trip
# **Validates: Requirements 7.3, 7.4, 7.6**
@settings(max_examples=100, deadline=None)
@given(data=st.binary(min_size=1, max_size=500),
       key=st.text(alphabet="0123456789abcdef", min_size=8, max_size=64),
       damage=st.sampled_from(["truncate", "delete"]))
def test_property_5_cache_round_trip(data, key, damage):
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        clip = root / "clip.mp4"
        clip.write_bytes(data)
        cache_dir = root / "cache"
        cache_store(cache_dir, key, clip)
        hit = cache_lookup(cache_dir, key, _probe_nonempty)
        assert hit is not None and hit.read_bytes() == data
        assert not list(cache_dir.glob("*.part"))
        stored = cache_dir / f"{key}.mp4"
        if damage == "truncate":
            stored.write_bytes(b"")
        else:
            stored.unlink()
        assert cache_lookup(cache_dir, key, _probe_nonempty) is None


# --- Property 6 -------------------------------------------------------------
import re as _re

from speaker_ai.progress import ProgressReporter, parse_percent

_PCT_LINE = _re.compile(r"(\d+)%")

_progress_line = st.one_of(
    st.text(max_size=40),
    st.integers(-50, 300).map(lambda n: f" 12%|### {n}%|"),
    st.integers(-50, 300).map(lambda n: f"{n} %"),
    st.tuples(st.integers(-5, 300), st.integers(-5, 300)).map(
        lambda t: f"[{t[0]}/{t[1]}]"),
    st.floats(allow_nan=False, allow_infinity=False,
              min_value=-1000, max_value=1000).map(lambda x: f"{x:.2f}%"),
)


# Feature: ai-animated-speaker-photo, Property 6: Progress percentages never decrease
# **Validates: Requirements 8.2**
@settings(max_examples=100, deadline=None)
@given(lines=st.lists(_progress_line, max_size=60))
def test_property_6_progress_percentages_never_decrease(lines):
    printed = []
    reporter = ProgressReporter(printer=printed.append, clock=lambda: 0.0)
    for line in lines:
        pct = parse_percent(line)
        assert pct is None or 0 <= pct <= 100
        reporter.feed_line(line)
    values = []
    for text in printed:
        m = _PCT_LINE.search(text)
        assert m, text
        values.append(int(m.group(1)))
    assert all(0 <= v <= 100 for v in values)
    assert values == sorted(values)


# ---- Property 7: Fallback never loses the video ------------------------------
import re as _re7
import shutil as _shutil7
import subprocess as _subprocess7
from unittest import mock as _mock7

from speaker_ai import cache as _ai_cache7

_P7_LEN = 2


class _P7Failure(Exception):
    pass


def _p7_raise_exc(kind):
    return {
        "runtime": RuntimeError("boom"),
        "value": ValueError("bad"),
        "os": OSError("disk"),
        "key": KeyError("k"),
        "timeout": TimeoutError("too slow"),
        "subprocess": _subprocess7.CalledProcessError(1, ["inference.py"]),
        "custom": _P7Failure("custom"),
    }[kind]


class _P7Backend(AnimationBackend):
    """Fake backend that fails in a configurable way."""
    name = "p7_fake"
    license_info = {}
    mode = "raise"          # raise | missing | empty | unavailable
    exc = RuntimeError("boom")
    calls = 0

    @classmethod
    def is_available(cls, out):
        if cls.mode == "unavailable":
            return False, "not installed"
        return True, ""

    def animate(self, photo, audio, params, device, workdir, progress, out):
        type(self).calls += 1
        if self.mode == "raise":
            raise self.exc
        if self.mode == "empty":
            p = Path(workdir) / "empty.mp4"
            p.write_bytes(b"")
            return p
        return Path(workdir) / "does_not_exist.mp4"  # "missing"


_p7_failure = st.one_of(
    st.tuples(st.just("raise"), st.sampled_from(
        ["runtime", "value", "os", "key", "timeout", "subprocess", "custom"])),
    st.tuples(st.sampled_from(["missing", "empty", "unavailable"]), st.just("")),
)


def _p7_configure(mode, kind):
    _P7Backend.mode = mode
    _P7Backend.exc = _p7_raise_exc(kind) if mode == "raise" else None
    _P7Backend.calls = 0


# Feature: ai-animated-speaker-photo, Property 7: Fallback never loses the video
# **Validates: Requirements 9.1, 9.2**
@settings(max_examples=100, deadline=None)
@given(failure=_p7_failure, backend_name=st.one_of(st.just("p7_fake"), st.text(max_size=12)),
       device=st.sampled_from(["auto", "cpu", "cuda"]), use_cache=st.booleans())
def test_property_7_generate_ai_clip_returns_none_on_any_failure(
        failure, backend_name, device, use_cache):
    mode, kind = failure
    _p7_configure(mode, kind)
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        photo, wav = td / "p.png", td / "n.wav"
        photo.write_bytes(b"photo")
        wav.write_bytes(b"audio")
        out = {"speaker_ai_backend": backend_name, "speaker_ai_device": device,
               "speaker_ai_cache": use_cache}
        with _mock7.patch.dict(_registry.REGISTRY, {"p7_fake": _P7Backend}), \
                _mock7.patch.object(_ai_cache7, "CACHE_DIR", td / "cache"), \
                _mock7.patch("speaker_ai.device.cuda_usable", return_value=False):
            result = speaker_ai.generate_ai_clip(None, photo, wav, out, td / "work")
        assert result is None
        # nothing but the (possibly empty) work folder is left behind
        assert not list((td / "work").glob("ai_*"))  # temp folders removed


def _p7_ffmpeg():
    return record_meu.find_ffmpeg()


@pytest.fixture(scope="module")
def _p7_assets(tmp_path_factory):
    ffmpeg = _p7_ffmpeg()
    if ffmpeg is None:
        pytest.skip("FFmpeg is not installed")
    d = tmp_path_factory.mktemp("p7")

    def ff(*args):
        _subprocess7.run([ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
                          *map(str, args)], check=True)

    ff("-f", "lavfi", "-i", f"testsrc=size=320x180:rate=25:duration={_P7_LEN}",
       "-f", "lavfi", "-i", f"sine=frequency=440:duration={_P7_LEN}",
       "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", d / "base.mp4")
    ff("-f", "lavfi", "-i", f"sine=frequency=300:duration={_P7_LEN}", d / "narration.wav")
    (d / "photos").mkdir()
    ff("-f", "lavfi", "-i", "color=c=0xb4785a:s=100x150", "-frames:v", "1",
       d / "photos" / "p.png")
    return dict(ffmpeg=ffmpeg, dir=d)


def _p7_info(ffmpeg, path):
    err = _subprocess7.run([ffmpeg, "-hide_banner", "-i", str(path)],
                           capture_output=True, text=True).stderr
    m = _re7.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", err)
    dur = int(m[1]) * 3600 + int(m[2]) * 60 + float(m[3])
    return dur, "Audio:" in err, "Video:" in err


# Feature: ai-animated-speaker-photo, Property 7: Fallback never loses the video
# **Validates: Requirements 9.1, 9.2**
@settings(max_examples=20, deadline=None,  # real FFmpeg per example; the input space is ~10 values
          suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(failure=_p7_failure)
def test_property_7_add_speaker_keeps_playable_video_on_backend_failure(_p7_assets, failure):
    mode, kind = failure
    _p7_configure(mode, kind)
    ffmpeg = _p7_assets["ffmpeg"]
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        mp4, wav = td / "v.mp4", td / "v_narration.wav"
        _shutil7.copyfile(_p7_assets["dir"] / "base.mp4", mp4)
        _shutil7.copyfile(_p7_assets["dir"] / "narration.wav", wav)
        out = record_meu.normalize({})["output"]
        out.update(speaker=True, speaker_engine="ai", speaker_ai_backend="p7_fake",
                   speaker_ai_device="cpu", speaker_ai_cache=False,
                   speaker_folder=str(_p7_assets["dir"] / "photos"), speaker_photo="p.png")
        with _mock7.patch.dict(_registry.REGISTRY, {"p7_fake": _P7Backend}):
            record_meu.add_speaker(ffmpeg, mp4, out, wav)  # must not raise
        dur, has_audio, has_video = _p7_info(ffmpeg, mp4)
        assert abs(dur - _P7_LEN) < 0.2
        assert has_audio and has_video
