"""Smoke tests for the optional AI speaker engine: nothing heavy is loaded by default,
nothing third-party is shipped. Covers requirements 10.1-10.5, 12.1, 12.2, 12.3, 12.5.
"""
import ast
import os
import re
import shutil
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent

LOAD = textwrap.dedent("""
    import importlib.util, sys
    spec = importlib.util.spec_from_file_location("record_meu_smoke", r"{root}/record-meu.py")
    rm = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(rm)
""")


def run_python(code):
    env = dict(os.environ)
    env.pop("PYTHONPATH", None)
    return subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=env, text=True,
                          capture_output=True, timeout=120)


def test_import_loads_no_ai_modules():
    """Req 10.1: importing record-meu loads no speaker_ai, torch or numpy module."""
    code = LOAD.format(root=ROOT.as_posix()) + textwrap.dedent("""
        bad = sorted(m for m in sys.modules
                     if m.split(".")[0] in ("speaker_ai", "torch", "numpy"))
        print("BAD:" + ",".join(bad))
    """)
    r = run_python(code)
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip().splitlines()[-1] == "BAD:", r.stdout


@pytest.mark.parametrize("engine", ["did", "command", "motion", "bogus"])
def test_non_ai_engines_do_not_import_speaker_ai(engine, tmp_path):
    """Req 10.2: only the `ai` engine imports speaker_ai."""
    code = LOAD.format(root=ROOT.as_posix()) + textwrap.dedent(f"""
        from pathlib import Path
        rm.generate_talking_head("ffmpeg", Path("missing.png"), Path("missing.wav"),
                                 {{"speaker_engine": {engine!r}}}, Path(r"{tmp_path.as_posix()}") / "w")
        bad = sorted(m for m in sys.modules
                     if m.split(".")[0] in ("speaker_ai", "torch", "numpy"))
        print("BAD:" + ",".join(bad))
    """)
    r = run_python(code)
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip().splitlines()[-1] == "BAD:", r.stdout


def _requirement_names(path):
    names = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.split("#", 1)[0].strip()
        if line:
            names.append(re.split(r"[<>=!~;\[ ]", line, maxsplit=1)[0].lower().replace("_", "-"))
    return names


def test_requirements_txt_has_no_ai_entry():
    """Req 10.3."""
    names = _requirement_names(ROOT / "requirements.txt")
    forbidden = {"torch", "torchvision", "torchaudio", "numpy", "sadtalker", "gfpgan", "facexlib",
                 "basicsr", "face-alignment", "safetensors", "kornia", "librosa", "scipy",
                 "fastapi", "uvicorn", "python-multipart"}
    assert not forbidden & set(names), names
    assert not any("sadtalker" in n or "speaker" in n for n in names)


def test_requirements_ai_exists():
    """Req 10.4."""
    assert (ROOT / "requirements-ai.txt").is_file()


def test_remote_imports_only_standard_library():
    """Req 10.5."""
    tree = ast.parse((ROOT / "speaker_ai" / "remote.py").read_text(encoding="utf-8"))
    stdlib = set(sys.stdlib_module_names) if hasattr(sys, "stdlib_module_names") else None
    assert stdlib is not None, "needs Python 3.10+"
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(a.name.split(".")[0] for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0, "relative import in remote.py"
            imported.add((node.module or "").split(".")[0])
    assert imported, "no imports found"
    assert imported <= stdlib, sorted(imported - stdlib)


WEIGHT_SUFFIXES = (".pth", ".pt", ".pth.tar", ".safetensors", ".ckpt", ".h5", ".dat")
SKIP_DIRS = {".git", ".venv", "venv", "tools", ".cache", "vscode-demo-profile", ".hypothesis",
             ".pytest_cache", "__pycache__", "node_modules"}


def test_no_weight_files_in_repository():
    """Req 12.2: model weights are never shipped in the repository."""
    found = []
    for dirpath, dirnames, filenames in os.walk(ROOT):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        found += [os.path.join(dirpath, f) for f in filenames if f.lower().endswith(WEIGHT_SUFFIXES)]
    assert not found, found


def test_license_register_has_all_columns():
    """Req 12.1: every register row has all required columns, filled."""
    lines = (ROOT / "THIRD_PARTY_LICENSES.md").read_text(encoding="utf-8").splitlines()
    start = next(i for i, l in enumerate(lines) if l.startswith("| Name |"))
    header = [c.strip().lower() for c in lines[start].strip("|").split("|")]
    for col in ("name", "version", "license", "source url", "redistribution allowed", "date checked"):
        assert col in header, header
    rows = []
    for l in lines[start + 2:]:
        if not l.startswith("|"):
            break
        rows.append([c.strip() for c in re.split(r"(?<!\\)\|", l.strip())[1:-1]])
    assert len(rows) >= 5
    for row in rows:
        assert len(row) == len(header), row
        for col in ("name", "version", "license", "source url", "redistribution allowed", "date checked"):
            assert row[header.index(col)], (col, row)
        assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", row[header.index("date checked")]), row
        if not row[header.index("redistribution allowed")].lower().startswith("yes"):
            assert "do not redistribute" in " ".join(row).lower(), row


@pytest.mark.skipif(shutil.which("bash") is None, reason="bash is not installed")
def test_install_script_dry_run_exits_zero(tmp_path):
    """Req 12.3, 12.5: `--yes --dry-run` succeeds and changes nothing."""
    script = ROOT / "scripts" / "install_sadtalker.sh"
    target = tmp_path / "SadTalker"
    r = subprocess.run(["bash", str(script), "--yes", "--dry-run", "--cpu", "--dir", str(target)],
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    assert "THIRD_PARTY_LICENSES.md" in r.stdout
    assert not target.exists()
