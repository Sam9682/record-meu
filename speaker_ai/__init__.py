"""AI animated speaker (optional, loaded only for speaker_engine = ai)."""
from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path


def _warn(step: str, detail) -> None:
    print(f"    [ai] warning: {step} failed: {detail}; using the motion overlay")


def generate_ai_clip(ffmpeg, photo, wav, out, workdir):
    """Return a Talking_Clip path inside `workdir`, or None after a warning.

    Steps: parameters, cache lookup, backend lookup, availability, device,
    animate (with timeout), cache store. The returned file is a copy that the
    caller may delete; the cache itself is never deleted. `ffmpeg` is unused
    here (the cache probe finds FFmpeg itself) and kept for the hook signature.
    """
    from . import cache, registry
    from .base import _to_bool, ai_params
    from .device import cuda_usable, resolve_device
    from .progress import ProgressReporter

    out = out or {}
    photo, wav, workdir = Path(photo), Path(wav), Path(workdir)
    progress = ProgressReporter()
    tmp = None
    step = "parameters"
    try:
        params = ai_params(out)
        use_cache = _to_bool(out.get("speaker_ai_cache", True))
        workdir.mkdir(parents=True, exist_ok=True)
        result = workdir / "ai_talking_clip.mp4"

        step = "cache lookup"
        key = None
        if use_cache:
            try:
                key = cache.cache_key(photo, wav, params)
                hit = cache.lookup(cache.CACHE_DIR, key)
            except Exception as exc:  # a broken cache must not block generation
                print(f"    [ai] warning: cache lookup failed: {exc}; continuing without cache")
                key, hit = None, None
            if hit is not None:
                shutil.copyfile(hit, result)
                progress.stage("cache lookup... hit")
                return result
            progress.stage("cache lookup... miss")

        step = "backend lookup"
        backend_cls = registry.get_backend(params.backend)
        if backend_cls is None:
            _warn(step, f"unknown backend '{params.backend}' "
                        f"(registered: {', '.join(registry.registered_names()) or 'none'})")
            return None

        requested = str(out.get("speaker_ai_device", "auto") or "auto")
        step = "availability check"
        if requested != "remote":  # a remote run needs no local install
            ok, message = backend_cls.is_available(out)
            if not ok:
                _warn(step, message)
                return None

        step = "device selection"
        device, warning = resolve_device(requested, cuda_usable() if requested in ("auto", "cuda") else False)
        if warning:
            print(f"    [ai] warning: {warning}")

        step = "animation"
        tmp = Path(tempfile.mkdtemp(prefix="ai_", dir=str(workdir)))
        progress.stage(f"generating with {params.backend} on {device}")
        if device == "remote":
            from .remote import animate_remote
            from .sadtalker import _timeout_seconds
            token_env = str(out.get("speaker_ai_remote_token_env") or "")
            token = os.environ.get(token_env) if token_env else None
            clip = animate_remote(str(out.get("speaker_ai_remote_url") or ""), token,
                                  photo, wav, params, tmp, progress,
                                  _timeout_seconds(out))
        else:
            clip = backend_cls().animate(photo, wav, params, device, tmp, progress, out)
        clip = Path(clip)
        if not clip.is_file() or clip.stat().st_size == 0:
            raise RuntimeError("backend returned no clip file")

        shutil.copyfile(clip, result)
        if use_cache and key is not None:
            step = "cache store"
            try:
                cache.store(cache.CACHE_DIR, key, result)
            except Exception as exc:  # the clip is still usable
                print(f"    [ai] warning: cache store failed: {exc}")
        progress.stage("compositing")
        return result
    except Exception as exc:
        _warn(step, exc)
        return None
    finally:
        if tmp is not None:
            shutil.rmtree(tmp, ignore_errors=True)
