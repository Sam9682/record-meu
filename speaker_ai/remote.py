"""Client for the Remote_Server protocol (standard library only).

POST {url}/v1/animate            multipart: photo, audio, params (JSON) -> 202 {"job_id": ...}
GET  {url}/v1/jobs/{id}          -> {"status": queued|running|done|error, "percent": n, "error": "..."}
GET  {url}/v1/jobs/{id}/result   -> video/mp4 bytes
"""
import dataclasses
import json
import mimetypes
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

POLL_INTERVAL_S = 3.0


class RemoteError(RuntimeError):
    """Any failure talking to the Remote_Server."""


def _multipart(fields: dict, files: dict) -> tuple:
    """Return (body, content_type). `files` maps name -> Path."""
    boundary = "----speakerai" + uuid.uuid4().hex
    parts = []
    for name, value in fields.items():
        parts.append(
            f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n'
            f"Content-Type: application/json\r\n\r\n{value}\r\n".encode("utf-8"))
    for name, path in files.items():
        ctype = mimetypes.guess_type(str(path))[0] or "application/octet-stream"
        parts.append(
            (f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"; '
             f'filename="{Path(path).name}"\r\nContent-Type: {ctype}\r\n\r\n').encode("utf-8")
            + Path(path).read_bytes() + b"\r\n")
    parts.append(f"--{boundary}--\r\n".encode("utf-8"))
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


def _request(url: str, token, timeout: float, data=None, content_type=None) -> bytes:
    headers = {}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if content_type:
        headers["Content-Type"] = content_type
    req = urllib.request.Request(url, data=data, headers=headers,
                                 method="POST" if data is not None else "GET")
    try:
        with urllib.request.urlopen(req, timeout=max(1.0, timeout)) as resp:
            return resp.read()
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = exc.read().decode("utf-8", "replace")[:200]
        except Exception:
            pass
        raise RemoteError(f"Remote server returned HTTP {exc.code} for {url}"
                          + (f": {detail}" if detail else "")) from exc
    except urllib.error.URLError as exc:
        raise RemoteError(f"Cannot reach remote server at {url}: {exc.reason}") from exc
    except (OSError, TimeoutError) as exc:
        raise RemoteError(f"Connection to remote server failed ({url}): {exc}") from exc


def _json(raw: bytes, what: str) -> dict:
    try:
        data = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise RemoteError(f"Remote server sent invalid JSON for {what}") from exc
    if not isinstance(data, dict):
        raise RemoteError(f"Remote server sent an unexpected reply for {what}")
    return data


def animate_remote(url, token, photo, audio, params, workdir, progress,
                   timeout_s) -> Path:
    """Upload photo and audio, poll the job, download the clip into `workdir`.

    `token` is the bearer token value (read by the caller from the env variable
    named in `speaker_ai_remote_token_env`); None or empty sends no header.
    Raises RemoteError on connection failure, HTTP error, status "error" or timeout.
    """
    base = str(url or "").rstrip("/")
    if not base:
        raise RemoteError("speaker_ai_remote_url is empty")
    deadline = time.monotonic() + float(timeout_s)

    def left() -> float:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise RemoteError(f"Remote animation timed out after {timeout_s:g} s")
        return remaining

    payload = dataclasses.asdict(params) if dataclasses.is_dataclass(params) else dict(params)
    body, ctype = _multipart({"params": json.dumps(payload, sort_keys=True)},
                             {"photo": Path(photo), "audio": Path(audio)})
    progress.stage(f"uploading to {base}")
    reply = _json(_request(f"{base}/v1/animate", token, left(), body, ctype), "upload")
    job_id = reply.get("job_id")
    if not job_id:
        raise RemoteError("Remote server did not return a job_id")

    progress.stage("waiting for remote job")
    job_url = f"{base}/v1/jobs/{urllib.parse.quote(str(job_id), safe='')}"
    while True:
        status = _json(_request(job_url, token, left()), "job status")
        state = status.get("status")
        percent = status.get("percent")
        if isinstance(percent, (int, float)) and not isinstance(percent, bool):
            progress.feed_line(f"{percent}%")
        if state == "done":
            break
        if state == "error":
            raise RemoteError("Remote job failed: " + str(status.get("error") or "unknown error"))
        if state not in ("queued", "running"):
            raise RemoteError(f"Remote server sent unknown status {state!r}")
        progress.heartbeat(time.monotonic())
        time.sleep(min(POLL_INTERVAL_S, left()))

    progress.stage("downloading result")
    data = _request(f"{job_url}/result", token, left())
    if not data:
        raise RemoteError("Remote server returned an empty result")
    dest = Path(workdir) / "remote_clip.mp4"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(data)
    return dest
