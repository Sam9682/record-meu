"""Pure logic for the AI speaker batch mode (see .kiro/specs/ai-speaker-batch-mode).

No heavy imports here: speaker_ai is never imported at module level.
"""
from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
BATCH_DIR = SCRIPT_DIR / ".cache" / "speaker-ai-batch"

_warned: set = set()


def _warn_once(key, message: str) -> None:
    if key in _warned:
        return
    _warned.add(key)
    print(f"!!! {message}")


def effective_batch_flag(step: dict, out: dict) -> bool:
    """Step 'on'/'off' wins; anything else (incl. invalid) inherits the output flag."""
    value = (step or {}).get("speaker_ai_batch", "inherit")
    if value == "on":
        return True
    if value == "off":
        return False
    if value != "inherit":
        _warn_once(("step-flag", repr(value)),
                   f"Invalid speaker_ai_batch value {value!r} on a step "
                   "(expected inherit, on or off); treated as 'inherit'")
    return bool((out or {}).get("speaker_ai_batch", False))


@dataclass
class Window:
    step_index: int
    start: float          # seconds in the final video
    end: float
    wav: Path | None      # narration of this step only
    batched: bool


@dataclass
class Plan:
    mode: str                                   # "whole" or "windows"
    windows: list = field(default_factory=list)


def plan_speaker_windows(cues_with_flags, out, durations=None) -> Plan:
    """Decide between the whole-track path and per-step windows. No I/O.

    cues_with_flags: iterable of (step_index, start, end, step[, wav]) where
    step is the step dict (its speaker_ai_batch key is resolved here).
    durations: optional {step_index: seconds}; used as end = start + duration
    when a cue's end is None.
    """
    if (out or {}).get("speaker_engine", "motion") != "ai":
        return Plan("whole", [])
    windows = []
    for cue in cues_with_flags or []:
        index, start, end, step = cue[0], cue[1], cue[2], cue[3]
        wav = cue[4] if len(cue) > 4 else None
        if end is None and durations and index in durations:
            end = start + durations[index]
        if end is None:
            continue
        windows.append(Window(index, float(start), float(end),
                              Path(wav) if wav is not None else None,
                              effective_batch_flag(step, out)))
    if not any(w.batched for w in windows):
        return Plan("whole", [])
    return Plan("windows", windows)


def write_manifest(folder: Path, manifest: dict) -> None:
    """Write folder/manifest.json through a temp file and an atomic os.replace."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / "manifest.json"
    fd, tmp = tempfile.mkstemp(prefix=".manifest-", suffix=".tmp", dir=folder)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(manifest, fh, indent=2, ensure_ascii=False)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, target)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def read_manifest(path: Path) -> dict | None:
    """Read a manifest file (or a folder holding manifest.json).

    Returns None with a warning when the file is unreadable or not valid JSON.
    """
    path = Path(path)
    if path.is_dir():
        path = path / "manifest.json"
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError) as exc:
        print(f"!!! Batch manifest {path} is unreadable or invalid ({exc}); skipped")
        return None
    if not isinstance(data, dict):
        print(f"!!! Batch manifest {path} is not a JSON object; skipped")
        return None
    return data


def summarize(manifest: dict) -> dict:
    """Count job statuses. complete is true only when every job is done."""
    counts = {"pending": 0, "done": 0, "failed": 0}
    jobs = manifest.get("jobs") or []
    for job in jobs:
        status = job.get("status", "pending")
        counts[status if status in counts else "pending"] += 1
    counts["complete"] = bool(jobs) and counts["done"] == len(jobs)
    return counts


def select_manifests(queue_dir: Path | None = None, only: Path | None = None) -> list:
    """Return manifest paths that have at least one non-done job.

    With `only`, return just that manifest (file or folder), whatever its state.
    """
    if only is not None:
        only = Path(only)
        return [only / "manifest.json" if only.is_dir() else only]
    queue_dir = Path(queue_dir) if queue_dir is not None else BATCH_DIR
    if not queue_dir.is_dir():
        return []
    selected = []
    for path in sorted(queue_dir.glob("*/manifest.json")):
        manifest = read_manifest(path)
        if manifest is None:
            continue
        counts = summarize(manifest)
        if counts["pending"] or counts["failed"]:
            selected.append(path)
    return selected


# ---------------------------------------------------------------- batch run

def _load_recorder():
    """The record-meu.py module (its name has a hyphen): reuse the running
    script when it is the one, else load the file once."""
    import importlib.util
    import sys
    main = sys.modules.get("__main__")
    if main is not None and hasattr(main, "overlay_windows") and hasattr(main, "find_ffmpeg"):
        return main
    mod = sys.modules.get("record_meu")
    if mod is None:
        spec = importlib.util.spec_from_file_location("record_meu", SCRIPT_DIR / "record-meu.py")
        mod = importlib.util.module_from_spec(spec)
        sys.modules["record_meu"] = mod
        spec.loader.exec_module(mod)
    return mod


def _job_wav(job: dict) -> Path:
    """Job wav paths are relative to BATCH_DIR (<id>/step<N>.wav)."""
    return BATCH_DIR / job["wav"]


def _combined_narration(ffmpeg, jobs, length, dest: Path):
    """One WAV with each job's narration at its start time (drives the
    Moving_Photo motion). None when it cannot be built."""
    import subprocess
    items = [j for j in jobs if _job_wav(j).is_file()]
    if not items:
        return None
    cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-y"]
    parts = []
    for n, job in enumerate(items):
        cmd += ["-i", str(_job_wav(job))]
        ms = max(0, int(float(job["start"]) * 1000))
        parts.append(f"[{n}:a]adelay={ms}:all=1[a{n}]")
    labels = "".join(f"[a{n}]" for n in range(len(items)))
    parts.append(f"{labels}amix=inputs={len(items)}:duration=longest:"
                 f"dropout_transition=0,volume={len(items)}[o]")
    cmd += ["-filter_complex", ";".join(parts), "-map", "[o]", "-t", f"{length:.3f}",
            "-ar", "16000", "-ac", "1", str(dest)]
    try:
        subprocess.run(cmd, check=True, capture_output=True)
    except (OSError, subprocess.CalledProcessError):
        return None
    return dest


def rebuild_final_mp4(ffmpeg, manifest: dict, folder: Path) -> bool:
    """Redraw the final MP4 from the Base_MP4: `done` clips in their windows,
    the Moving_Photo elsewhere. The previous final MP4 is replaced only on
    success; on failure it is kept with a warning and False is returned."""
    import re
    import subprocess
    folder = Path(folder)
    final = Path(manifest["final_mp4"])
    tmp = final.with_name(final.stem + "_batch.mp4")
    narration = folder / "narration_all.wav"
    try:
        rec = _load_recorder()
        base = Path(manifest["base_mp4"])
        if not base.is_file():
            raise RuntimeError(f"Base MP4 not found: {base}")
        video = manifest.get("video") or {}
        probe = subprocess.run([ffmpeg, "-hide_banner", "-i", str(base)],
                               capture_output=True, text=True)
        md = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", probe.stderr)
        ms = re.search(r"Video:.*?,\s*(\d{2,5})x(\d{2,5})", probe.stderr)
        if md and ms:
            length = int(md[1]) * 3600 + int(md[2]) * 60 + float(md[3])
            vw, vh = int(ms[1]), int(ms[2])
        else:
            length, vw, vh = video["length"], video["width"], video["height"]
        jobs = manifest.get("jobs") or []
        windows = []
        for job in jobs:
            clip = job.get("clip")
            if job.get("status") != "done" or not clip or not Path(clip).is_file():
                clip = None
            windows.append((float(job["start"]), float(job["end"]), clip))
        wav = _combined_narration(ffmpeg, jobs, length, narration)
        rec.overlay_windows(ffmpeg, base, tmp, windows, manifest.get("output") or {},
                            vw, vh, length, photo=manifest["photo"], narration_wav=wav)
        os.replace(tmp, final)
        return True
    except Exception as exc:
        print(f"!!! Rebuild of {final.name} failed ({str(exc)[:300]}) - "
              "previous MP4 kept")
        return False
    finally:
        for p in (tmp, narration):
            try:
                Path(p).unlink(missing_ok=True)
            except OSError:
                pass


def list_batch() -> int:
    """Print one line per manifest of the queue. Never imports speaker_ai."""
    paths = sorted(BATCH_DIR.glob("*/manifest.json")) if BATCH_DIR.is_dir() else []
    shown = 0
    for path in paths:
        manifest = read_manifest(path)
        if manifest is None:
            continue
        counts = summarize(manifest)
        name = Path(manifest.get("final_mp4", path.parent.name)).name
        print(f"{name}: {counts['pending']} pending, {counts['done']} done, "
              f"{counts['failed']} failed, "
              f"{'complete' if counts['complete'] else 'not complete'}")
        shown += 1
    if not shown:
        print("The AI speaker batch queue is empty.")
    return 0


def _save(folder: Path, manifest: dict) -> None:
    try:
        write_manifest(folder, manifest)
    except OSError as exc:
        print(f"!!! Cannot save {folder / 'manifest.json'} ({exc})")


def _run_manifest(path: Path, ffmpeg) -> tuple:
    """Process one manifest. Returns (ok, interrupted)."""
    import shutil
    manifest = read_manifest(path)
    if manifest is None:
        return False, False
    folder = path.parent
    jobs = manifest.get("jobs") or []
    name = Path(manifest.get("final_mp4", str(path))).name
    todo = [j for j in jobs if j.get("status") != "done"]
    if manifest.get("complete") or not todo:
        print(f"{name}: nothing pending")
        return True, False
    if not Path(manifest.get("base_mp4", "")).is_file():
        print(f"!!! {name}: Base MP4 is missing - jobs marked failed")
        for job in todo:
            job["status"], job["error"] = "failed", "Base MP4 is missing"
        _save(folder, manifest)
        return False, False

    from speaker_ai import generate_ai_clip  # lazy: only for a batch run
    out = manifest.get("output") or {}
    photo = manifest.get("photo")
    total = len(jobs)
    all_ok = True
    clips_dir = folder / "clips"
    for i, job in enumerate(jobs, 1):
        if job.get("status") == "done":
            continue
        print(f"[{i}/{total}] {name}: step {job.get('step_index', i - 1) + 1} "
              f"({job['start']}s-{job['end']}s)")
        workdir = folder / "work" / str(i)
        try:
            wav = _job_wav(job)
            if not wav.is_file():
                raise RuntimeError(f"narration WAV not found: {wav}")
            clip = generate_ai_clip(ffmpeg, photo, wav, out, workdir)
            if clip is None:
                raise RuntimeError("the AI engine returned no clip (see warnings above)")
            clips_dir.mkdir(parents=True, exist_ok=True)
            target = clips_dir / f"{i}.mp4"
            shutil.copyfile(clip, target)
            job["clip"], job["status"], job["error"] = str(target), "done", None
        except KeyboardInterrupt:
            job["status"] = "pending"
            _save(folder, manifest)
            print("!!! Interrupted - this job stays pending; finished ones are kept")
            return False, True
        except Exception as exc:
            job["status"], job["error"] = "failed", str(exc)[:300]
            print(f"!!! Job {i}/{total} failed: {job['error']}")
            all_ok = False
        finally:
            shutil.rmtree(workdir, ignore_errors=True)
        _save(folder, manifest)
    shutil.rmtree(folder / "work", ignore_errors=True)

    if any(j.get("status") == "done" for j in jobs):
        rebuilt = rebuild_final_mp4(ffmpeg, manifest, folder)
        all_ok = all_ok and rebuilt
        if rebuilt and all(j.get("status") == "done" for j in jobs):
            for job in jobs:
                try:
                    _job_wav(job).unlink(missing_ok=True)
                except OSError:
                    pass
                job["clip"] = None
            try:
                Path(manifest["base_mp4"]).unlink(missing_ok=True)
            except OSError:
                pass
            shutil.rmtree(clips_dir, ignore_errors=True)
            manifest["complete"] = True
            _save(folder, manifest)
            print(f"{name}: complete")
    return all_ok, False


def run_batch(only: Path | None = None) -> int:
    """Generate the pending clips and rebuild the final MP4s. Exit code:
    0 ok / nothing pending, 1 a job or rebuild failed, 130 interrupted."""
    paths = select_manifests(BATCH_DIR, only)
    if not paths:
        print("Nothing pending in the AI speaker batch queue.")
        return 0
    ffmpeg = _load_recorder().find_ffmpeg()
    if not ffmpeg:
        print("!!! ffmpeg not found")
        return 1
    code = 0
    for path in paths:
        ok, interrupted = _run_manifest(Path(path), ffmpeg)
        if interrupted:
            return 130
        if not ok:
            code = 1
    return code
