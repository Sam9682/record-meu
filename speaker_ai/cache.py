"""Animation_Cache: Talking_Clips stored by content hash.

Layout: `.cache/speaker-ai/<key>.mp4`, written as `<key>.mp4.part` and renamed
once complete. The cache is never deleted by the Recorder.
"""
from __future__ import annotations
import dataclasses
import hashlib
import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Callable, Optional

from .base import AnimationParams

# Cache in the work folder ($RECMEU_HOME, else the current directory).
from speaker_batch import work_dir

CACHE_DIR = work_dir() / ".cache" / "speaker-ai"


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def cache_key(photo: Path, audio: Path, params: AnimationParams) -> str:
    """Hex SHA-256 over photo bytes, audio bytes, backend and Model_Parameters.

    Device, paths, remote URL, token variable and timeout are not part of
    `AnimationParams`, so they cannot influence the key.
    """
    fields = dataclasses.asdict(params)
    payload = "".join((
        _sha256_file(Path(photo)),
        _sha256_file(Path(audio)),
        str(params.backend),
        json.dumps(fields, sort_keys=True),
    ))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _find_ffmpeg() -> Optional[str]:
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return None


def ffmpeg_probe(path: Path) -> bool:
    """True when FFmpeg can decode the whole file without error.

    When FFmpeg is not installed the file cannot be checked, so only a
    non-empty file is accepted.
    """
    path = Path(path)
    try:
        if not path.is_file() or path.stat().st_size == 0:
            return False
    except OSError:
        return False
    ffmpeg = _find_ffmpeg()
    if not ffmpeg:
        return True
    try:
        res = subprocess.run(
            [ffmpeg, "-hide_banner", "-v", "error", "-i", str(path),
             "-f", "null", "-"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            timeout=120)
    except (OSError, subprocess.SubprocessError):
        return False
    return res.returncode == 0


def clip_path(cache_dir: Path, key: str) -> Path:
    return Path(cache_dir) / f"{key}.mp4"


def lookup(cache_dir: Path, key: str,
           probe: Callable[[Path], bool] = ffmpeg_probe) -> Optional[Path]:
    """Return the cached clip for `key`, or None on a miss.

    A missing, empty or unreadable file (per `probe`) is a miss.
    """
    path = clip_path(cache_dir, key)
    try:
        if not path.is_file() or path.stat().st_size == 0:
            return None
        return path if probe(path) else None
    except Exception:
        return None


def store(cache_dir: Path, key: str, clip: Path) -> Path:
    """Copy `clip` into the cache under `key`: write `.part`, then rename."""
    cache_dir = Path(cache_dir)
    cache_dir.mkdir(parents=True, exist_ok=True)
    dest = clip_path(cache_dir, key)
    part = dest.with_name(dest.name + ".part")
    try:
        shutil.copyfile(clip, part)
        os.replace(part, dest)  # replaces a corrupt older file
    finally:
        if part.exists():
            try:
                part.unlink()
            except OSError:
                pass
    return dest
