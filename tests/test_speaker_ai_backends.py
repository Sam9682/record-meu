"""Unit tests for the SadTalker backend and the remote client (no GPU, no network)."""
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from speaker_ai import sadtalker  # noqa: E402
from speaker_ai.base import AnimationParams  # noqa: E402
from speaker_ai.progress import ProgressReporter  # noqa: E402
from speaker_ai.remote import RemoteError, animate_remote  # noqa: E402
from speaker_ai.sadtalker import SadTalkerBackend, build_command  # noqa: E402

PARAMS = AnimationParams("sadtalker", "crop", False, 1.0, 0, 256)


def _reporter():
    lines = []
    return ProgressReporter(printer=lines.append), lines


# ---------- build_command (3.1-3.5, 4.1, 4.2) ----------

def _cmd(device="cuda", still=False):
    params = AnimationParams("sadtalker", "full", still, 1.5, 7, 512)
    return build_command("py", "inf.py", "p.png", "a.wav", params, device, "out")


def test_build_command_cuda_not_still():
    cmd = _cmd("cuda", False)
    assert cmd[:2] == ["py", "inf.py"]
    pairs = dict(zip(cmd[2::2], cmd[3::2]))
    assert pairs["--driven_audio"] == "a.wav"
    assert pairs["--source_image"] == "p.png"
    assert pairs["--result_dir"] == "out"
    assert pairs["--preprocess"] == "full"
    assert pairs["--size"] == "512"
    assert pairs["--expression_scale"] == "1.5"
    assert pairs["--pose_style"] == "7"
    assert "--cpu" not in cmd and "--still" not in cmd


def test_build_command_cpu_adds_cpu_flag():
    assert "--cpu" in _cmd("cpu")


def test_build_command_still_flag():
    assert "--still" in _cmd("cuda", True)


# ---------- availability (3.6) ----------

def test_unavailable_when_folder_missing(tmp_path):
    ok, msg = SadTalkerBackend.is_available({"speaker_ai_path": str(tmp_path / "nope")})
    assert not ok
    assert "install" in msg.lower()


def test_available_when_script_exists(tmp_path):
    (tmp_path / "inference.py").write_text("")
    ok, _ = SadTalkerBackend.is_available({"speaker_ai_path": str(tmp_path)})
    assert ok


def test_animate_raises_when_folder_missing(tmp_path):
    rep, _ = _reporter()
    with pytest.raises(FileNotFoundError):
        SadTalkerBackend().animate(tmp_path / "p.png", tmp_path / "a.wav", PARAMS, "cpu",
                                   tmp_path, rep, {"speaker_ai_path": str(tmp_path / "x")})


# ---------- stub inference.py run + license notice (3.1, 12.4) ----------

STUB = """
import sys, pathlib
args = sys.argv[1:]
outdir = pathlib.Path(args[args.index("--result_dir") + 1])
print("50%|")
(outdir / "clip.mp4").write_bytes(b"fakemp4")
"""


def _stub_dir(tmp_path, source=STUB):
    sad = tmp_path / "sad"
    sad.mkdir()
    (sad / "inference.py").write_text(source)
    return sad


def test_stub_run_returns_clip_and_prints_license_once(tmp_path, monkeypatch):
    monkeypatch.setattr(sadtalker, "_license_shown", False)
    sad = _stub_dir(tmp_path)
    out = {"speaker_ai_path": str(sad)}
    rep, lines = _reporter()
    clips = []
    for i in range(2):
        work = tmp_path / f"w{i}"
        work.mkdir()
        clips.append(SadTalkerBackend().animate(tmp_path / "p.png", tmp_path / "a.wav",
                                                PARAMS, "cuda", work, rep, out))
    assert all(c.read_bytes() == b"fakemp4" for c in clips)
    assert sum("own license" in line for line in lines) == 1
    assert any("50%" in line for line in lines)


def test_stub_nonzero_exit_raises(tmp_path):
    sad = _stub_dir(tmp_path, "import sys\nprint('boom')\nsys.exit(3)\n")
    rep, _ = _reporter()
    with pytest.raises(RuntimeError, match="code 3"):
        SadTalkerBackend().animate(tmp_path / "p.png", tmp_path / "a.wav", PARAMS, "cuda",
                                   tmp_path, rep, {"speaker_ai_path": str(sad)})


def test_stub_without_mp4_raises(tmp_path):
    sad = _stub_dir(tmp_path, "print('nothing')\n")
    rep, _ = _reporter()
    with pytest.raises(RuntimeError, match="no .mp4"):
        SadTalkerBackend().animate(tmp_path / "p.png", tmp_path / "a.wav", PARAMS, "cuda",
                                   tmp_path, rep, {"speaker_ai_path": str(sad)})


# ---------- remote client (4.5, 4.6, 4.7) ----------

class _Handler(BaseHTTPRequestHandler):
    mode = "ok"
    seen_auth = []

    def log_message(self, *a):
        pass

    def _send(self, code, body=b"", ctype="application/json"):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        self.seen_auth.append(self.headers.get("Authorization"))
        self.rfile.read(int(self.headers.get("Content-Length", 0)))
        if self.mode == "http_error":
            return self._send(500, b"server broke")
        self._send(202, json.dumps({"job_id": "j1", "queue": 0}).encode())

    def do_GET(self):
        if self.path.endswith("/result"):
            return self._send(200, b"MP4DATA", "video/mp4")
        if self.mode == "job_error":
            body = {"status": "error", "error": "gpu exploded"}
        else:
            body = {"status": "done", "percent": 100}
        self._send(200, json.dumps(body).encode())


@pytest.fixture
def server():
    _Handler.mode = "ok"
    _Handler.seen_auth = []
    srv = HTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}"
    srv.shutdown()
    srv.server_close()


def _files(tmp_path):
    (tmp_path / "p.png").write_bytes(b"png")
    (tmp_path / "a.wav").write_bytes(b"wav")
    return tmp_path / "p.png", tmp_path / "a.wav"


def test_remote_success_downloads_clip_with_token(server, tmp_path):
    photo, audio = _files(tmp_path)
    rep, lines = _reporter()
    clip = animate_remote(server, "secret", photo, audio, PARAMS, tmp_path / "w", rep, 30)
    assert clip.read_bytes() == b"MP4DATA"
    assert _Handler.seen_auth == ["Bearer secret"]
    assert any("100%" in line for line in lines)


def test_remote_http_error(server, tmp_path):
    _Handler.mode = "http_error"
    photo, audio = _files(tmp_path)
    rep, _ = _reporter()
    with pytest.raises(RemoteError, match="HTTP 500"):
        animate_remote(server, None, photo, audio, PARAMS, tmp_path / "w", rep, 30)


def test_remote_job_error_status(server, tmp_path):
    _Handler.mode = "job_error"
    photo, audio = _files(tmp_path)
    rep, _ = _reporter()
    with pytest.raises(RemoteError, match="gpu exploded"):
        animate_remote(server, None, photo, audio, PARAMS, tmp_path / "w", rep, 30)


def test_remote_unreachable(tmp_path):
    import socket
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    photo, audio = _files(tmp_path)
    rep, _ = _reporter()
    with pytest.raises(RemoteError):
        animate_remote(f"http://127.0.0.1:{port}", None, photo, audio, PARAMS,
                       tmp_path / "w", rep, 10)
