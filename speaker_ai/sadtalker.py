"""SadTalker backend: runs inference.py in its own interpreter (never imports torch)."""
from __future__ import annotations

import os
import queue
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from collections import deque
from pathlib import Path

from .base import AnimationBackend, AnimationParams
from .registry import register

from speaker_batch import work_dir

ROOT = work_dir()  # relative speaker_ai_path values are relative to the work folder
LICENSE_REGISTER = "THIRD_PARTY_LICENSES.md (https://github.com/Sam9682/record-meu)"
DEFAULT_PATH = "tools/SadTalker"
SCRIPT_NAME = "inference.py"
INSTALL_HINT = ("run scripts/install_sadtalker.sh (see README, section AI animated speaker) "
                "or set speaker_ai_path to your SadTalker folder")

_license_shown = False


def speaker_ai_dir(out: dict) -> Path:
    """SadTalker folder; a relative `speaker_ai_path` is relative to the script folder."""
    raw = str((out or {}).get("speaker_ai_path") or DEFAULT_PATH)
    path = Path(raw).expanduser()
    return path if path.is_absolute() else ROOT / path


def pick_python(sad_dir: Path) -> str:
    """Interpreter of `<sad_dir>/.venv` when present, else the current one."""
    for rel in (("bin", "python"), ("Scripts", "python.exe")):
        candidate = sad_dir / ".venv" / Path(*rel)
        if candidate.is_file():
            return str(candidate)
    return sys.executable


def build_command(python, script, photo, audio, params: AnimationParams,
                  device, outdir) -> list[str]:
    """Argument list (no shell) for SadTalker's inference.py."""
    cmd = [str(python), str(script),
           "--driven_audio", str(audio),
           "--source_image", str(photo),
           "--result_dir", str(outdir),
           "--preprocess", params.preprocess,
           "--size", str(params.resolution),
           "--expression_scale", str(params.expression_scale),
           "--pose_style", str(params.pose_style)]
    if params.still:
        cmd.append("--still")
    if device == "cpu":
        cmd.append("--cpu")
    return cmd


def kill_tree(proc: subprocess.Popen) -> None:
    """Kill the process and all its children."""
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                           capture_output=True, timeout=30)
        else:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
    except Exception:
        pass
    try:
        proc.kill()
    except Exception:
        pass
    try:
        proc.wait(timeout=10)
    except Exception:
        pass


def _find_result(outdir: Path) -> Path | None:
    clips = [p for p in outdir.rglob("*.mp4") if p.is_file() and p.stat().st_size > 0]
    return max(clips, key=lambda p: p.stat().st_mtime) if clips else None


def _timeout_seconds(out: dict) -> float:
    try:
        minutes = float((out or {}).get("speaker_ai_timeout_min", 30))
    except (TypeError, ValueError):
        minutes = 30.0
    return max(1.0, minutes) * 60.0


def _env_with_ffmpeg() -> dict:
    """Environment whose PATH resolves `ffmpeg` (SadTalker calls it by bare name).

    Without a system ffmpeg, expose the imageio-ffmpeg binary under that name.
    """
    env = dict(os.environ)
    if shutil.which("ffmpeg"):
        return env
    from .cache import _find_ffmpeg
    exe = _find_ffmpeg()
    if not exe:
        return env
    shim = Path(tempfile.gettempdir()) / f"record-meu-ffmpeg-{os.getuid() if hasattr(os, 'getuid') else 0}"
    name = "ffmpeg.exe" if os.name == "nt" else "ffmpeg"
    try:
        shim.mkdir(parents=True, exist_ok=True)
        link = shim / name
        if os.name == "nt":
            shutil.copy2(exe, link)
        else:
            if link.is_symlink() or link.exists():
                link.unlink()
            link.symlink_to(exe)
        env["PATH"] = str(shim) + os.pathsep + env.get("PATH", "")
    except OSError:
        pass
    return env


def run_streaming(cmd, cwd, progress, timeout_s: float, tail: deque | None = None) -> int:
    """Run `cmd`, feed each output line to `progress`. Kill the tree on timeout."""
    kwargs = {}
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    else:
        kwargs["start_new_session"] = True
    proc = subprocess.Popen(cmd, cwd=str(cwd), stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True, errors="replace",
                            bufsize=1, env=_env_with_ffmpeg(), **kwargs)
    lines: queue.Queue = queue.Queue()

    def _reader():
        try:
            for line in proc.stdout:
                lines.put(line)
        finally:
            lines.put(None)

    threading.Thread(target=_reader, daemon=True).start()
    deadline = time.monotonic() + timeout_s
    done = False
    while not done:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            kill_tree(proc)
            raise TimeoutError(f"SadTalker exceeded {timeout_s / 60:.0f} min")
        try:
            line = lines.get(timeout=min(1.0, remaining))
        except queue.Empty:
            progress.heartbeat(time.monotonic())
            continue
        if line is None:
            done = True
            continue
        line = line.rstrip()
        if tail is not None:
            tail.append(line)
        progress.feed_line(line)
        progress.heartbeat(time.monotonic())
    try:
        return proc.wait(timeout=max(1.0, deadline - time.monotonic()))
    except subprocess.TimeoutExpired:
        kill_tree(proc)
        raise TimeoutError(f"SadTalker exceeded {timeout_s / 60:.0f} min")


@register
class SadTalkerBackend(AnimationBackend):
    name = "sadtalker"
    license_info = {
        "name": "SadTalker license (see THIRD_PARTY_LICENSES.md)",
        "url": "https://github.com/OpenTalker/SadTalker",
        "redistribution": "not bundled; downloaded from upstream",
    }

    @classmethod
    def is_available(cls, out: dict) -> tuple[bool, str]:
        script = speaker_ai_dir(out) / SCRIPT_NAME
        if not script.is_file():
            return False, f"SadTalker not found ({script} is missing): {INSTALL_HINT}"
        # A venv left by an interrupted install has no torch: inference.py would crash on
        # its first import. Checked on disk, torch is never imported here.
        venv = script.parent / ".venv"
        if venv.is_dir() and not (any(venv.glob("lib/python*/site-packages/torch/__init__.py"))
                                  or (venv / "Lib" / "site-packages" / "torch" / "__init__.py").is_file()):
            return False, (f"SadTalker's environment {venv} has no PyTorch (install not "
                           f"finished): {INSTALL_HINT}")
        return True, ""

    def animate(self, photo, audio, params, device, workdir, progress, out) -> Path:
        global _license_shown
        sad_dir = speaker_ai_dir(out)
        script = sad_dir / SCRIPT_NAME
        if not script.is_file():
            raise FileNotFoundError(f"{script} not found: {INSTALL_HINT}")
        if not _license_shown:
            _license_shown = True
            progress.stage(f"SadTalker is used under its own license "
                           f"({self.license_info['name']}); see {LICENSE_REGISTER}")
        if device == "cpu":
            progress.stage("warning: on CPU generation can take several minutes "
                           "per second of speech")
        outdir = Path(workdir) / "sadtalker_out"
        outdir.mkdir(parents=True, exist_ok=True)
        cmd = build_command(pick_python(sad_dir), script, photo, audio, params,
                            device, outdir)
        tail: deque = deque(maxlen=15)
        code = run_streaming(cmd, sad_dir, progress, _timeout_seconds(out), tail)
        if code != 0:
            raise RuntimeError(f"SadTalker exited with code {code}: " + " | ".join(tail))
        clip = _find_result(outdir)
        if clip is None:
            raise RuntimeError("SadTalker wrote no .mp4: " + " | ".join(tail))
        return clip
