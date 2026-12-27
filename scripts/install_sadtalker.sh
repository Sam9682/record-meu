#!/usr/bin/env bash
# Install SadTalker (upstream) for the optional AI speaker engine (speaker_engine = "ai").
#
# Nothing from SadTalker is shipped in this repository. This script downloads the code and
# the weights from their upstream sources into tools/SadTalker (git-ignored), after the
# user has confirmed the licenses listed in THIRD_PARTY_LICENSES.md.
#
# Usage: scripts/install_sadtalker.sh [--cpu | --cuda] [--yes] [--dry-run] [--dir PATH]
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"

SADTALKER_URL="${SADTALKER_URL:-https://github.com/OpenTalker/SadTalker.git}"
# Commit recorded in THIRD_PARTY_LICENSES.md (the version whose licenses were checked).
SADTALKER_REF="${SADTALKER_REF:-ede53c597821f74383b1e5d4d217b1a18d36197d}"
RELEASE_URL="${SADTALKER_RELEASE_URL:-https://github.com/OpenTalker/SadTalker/releases/download/v0.0.2-rc}"
CPU_INDEX="${TORCH_CPU_INDEX:-https://download.pytorch.org/whl/cpu}"
CUDA_INDEX="${TORCH_CUDA_INDEX:-https://download.pytorch.org/whl/cu128}"  # has torch 2.8.0
PYTHON="${PYTHON:-python3}"
LICENSES_FILE="$REPO_ROOT/THIRD_PARTY_LICENSES.md"

# Weights needed by the default inference (inference.py: --size 256, mapping_00109 for
# still/non-full modes and mapping_00229 for the full-body modes). Legacy checkpoints
# (wav2lip, dlib landmarks, facevid2vid, BFM_Fitting) and the optional GFPGAN/facexlib
# enhancer weights are marked "do not redistribute" in the register and are not needed by
# default inference, so they are NOT downloaded. 512 weights are opt-in (--with-512).
WEIGHTS=(
  "SadTalker_V0.0.2_256.safetensors"
  "mapping_00109-model.pth.tar"
  "mapping_00229-model.pth.tar"
)
WEIGHTS_512=("SadTalker_V0.0.2_512.safetensors")

TARGET="$REPO_ROOT/tools/SadTalker"
DEVICE=""          # cpu | cuda | "" (auto-detect)
ASSUME_YES=0
DRY_RUN=0
WITH_512=0

usage() {
  cat <<EOF
Usage: $0 [options]

Install SadTalker from upstream into tools/SadTalker.

Options:
  --cpu          Install the CPU build of PyTorch.
  --cuda         Install the CUDA build of PyTorch (index: $CUDA_INDEX).
                 Without --cpu/--cuda the build is chosen by nvidia-smi.
  --yes, -y      Do not ask to confirm the licenses.
  --dry-run      Print the steps and change nothing.
  --dir PATH     Install into PATH instead of tools/SadTalker.
  --with-512     Also download the 512 px weights (--speaker_ai_resolution 512).
  --help, -h     Show this help.

Environment: PYTHON (interpreter for the venv, default python3), SADTALKER_REF,
SADTALKER_URL, TORCH_CPU_INDEX, TORCH_CUDA_INDEX.
Licenses: $LICENSES_FILE
EOF
}

die() { echo "error: $*" >&2; exit 1; }

while [ $# -gt 0 ]; do
  case "$1" in
    --cpu)      [ "$DEVICE" = "cuda" ] && die "--cpu and --cuda are exclusive"; DEVICE=cpu ;;
    --cuda)     [ "$DEVICE" = "cpu" ] && die "--cpu and --cuda are exclusive"; DEVICE=cuda ;;
    --yes|-y)   ASSUME_YES=1 ;;
    --dry-run)  DRY_RUN=1 ;;
    --with-512) WITH_512=1 ;;
    --dir)      [ $# -ge 2 ] || die "--dir needs a path"; TARGET="$2"; shift ;;
    --help|-h)  usage; exit 0 ;;
    *)          usage >&2; die "unknown option: $1" ;;
  esac
  shift
done

if [ -z "$DEVICE" ]; then
  if command -v nvidia-smi >/dev/null 2>&1 && nvidia-smi >/dev/null 2>&1; then
    DEVICE=cuda
  else
    DEVICE=cpu
  fi
  DEVICE_NOTE=" (auto-detected)"
else
  DEVICE_NOTE=""
fi

if [ "$DEVICE" = "cuda" ]; then TORCH_INDEX="$CUDA_INDEX"; else TORCH_INDEX="$CPU_INDEX"; fi
[ "$WITH_512" -eq 1 ] && WEIGHTS+=("${WEIGHTS_512[@]}")

if [ "$(uname -s)" = "MINGW64_NT" ] || [ -d "$TARGET/.venv/Scripts" ]; then
  VENV_BIN="$TARGET/.venv/Scripts"
else
  VENV_BIN="$TARGET/.venv/bin"
fi
VENV_PY="$VENV_BIN/python"

# Run a command, or only print it with --dry-run.
run() {
  if [ "$DRY_RUN" -eq 1 ]; then
    printf '[dry-run] %s\n' "$*"
  else
    "$@"
  fi
}
step() { printf '\n==> %s\n' "$*"; }

[ "$DRY_RUN" -eq 1 ] && echo "Dry run: steps are printed, nothing is changed."
echo "Target:  $TARGET"
echo "PyTorch: $DEVICE$DEVICE_NOTE ($TORCH_INDEX)"

# --- 1. Licenses -----------------------------------------------------------------------
step "License confirmation"
cat <<EOF
This script downloads third-party material from upstream sources. None of it is part of
this repository:
  - SadTalker code (Apache-2.0)         $SADTALKER_URL
  - SadTalker model weights             $RELEASE_URL
    (license unclear, no license file upstream: do not redistribute)
  - Python dependencies and PyTorch     see SadTalker's requirements.txt
The full register is in: $LICENSES_FILE
Use only photos you have the right to use, and follow the SadTalker disclaimer.
EOF
if [ "$ASSUME_YES" -eq 1 ]; then
  echo "Licenses accepted with --yes."
elif [ "$DRY_RUN" -eq 1 ]; then
  echo "[dry-run] would ask: Do you accept these licenses? [y/N]"
else
  [ -t 0 ] || die "no terminal to ask for confirmation. Re-run with --yes to accept the licenses."
  read -r -p "Do you accept these licenses and want to continue? [y/N] " answer
  case "$answer" in
    y|Y|yes|YES) ;;
    *) echo "Licenses not accepted. Nothing was installed."; exit 1 ;;
  esac
fi

# --- 2. Prerequisites ------------------------------------------------------------------
step "Check prerequisites"
MISSING=()
for tool in git "$PYTHON"; do
  command -v "$tool" >/dev/null 2>&1 || MISSING+=("$tool")
done
if ! command -v curl >/dev/null 2>&1 && ! command -v wget >/dev/null 2>&1; then
  MISSING+=("curl or wget")
fi
if [ ${#MISSING[@]} -gt 0 ]; then
  if [ "$DRY_RUN" -eq 1 ]; then
    echo "[dry-run] warning: missing tools: ${MISSING[*]}"
  else
    die "missing tools: ${MISSING[*]}"
  fi
else
  echo "git, $PYTHON and a downloader found."
fi

# --- 3. Clone --------------------------------------------------------------------------
# A full clone downloads the whole history plus the example videos and doc images, which is
# slow and often aborted by GitHub ("curl 92 HTTP/2 stream ... CANCEL", "early EOF",
# "invalid index-pack output"). Fetch only the pinned commit, without blobs up front, check
# out everything except docs/ and examples/ (not used by inference), force HTTP/1.1, retry,
# and remove the partial checkout after each failure so a rerun starts clean.
GIT_NET=(-c http.version=HTTP/1.1 -c http.lowSpeedLimit=1000 -c http.lowSpeedTime=60)
clone_sadtalker() {
  local attempt
  for attempt in 1 2 3 4; do
    if git init --quiet "$TARGET" \
       && git -C "$TARGET" remote add origin "$SADTALKER_URL" \
       && git -C "$TARGET" "${GIT_NET[@]}" fetch --depth 1 --filter=blob:none origin "$SADTALKER_REF" \
       && git -C "$TARGET" sparse-checkout set --no-cone '/*' '!/docs/' '!/examples/' \
            '/docs/sadtalker_logo.png' \
       && git -C "$TARGET" "${GIT_NET[@]}" checkout --quiet FETCH_HEAD; then
      return 0
    fi
    echo "Download of SadTalker failed (attempt $attempt/4), retrying..." >&2
    rm -rf "$TARGET"
    sleep $((attempt * 5))
  done
  die "could not download $SADTALKER_URL at $SADTALKER_REF. Check your network and rerun."
}

step "Clone SadTalker (upstream) into $TARGET"
if [ -d "$TARGET/.git" ] && git -C "$TARGET" rev-parse --verify --quiet HEAD >/dev/null 2>&1; then
  echo "Already cloned, keeping it."
else
  if [ -d "$TARGET/.git" ] && [ -z "$(ls -A "$TARGET" | grep -vx '\.git')" ]; then
    echo "Removing the incomplete checkout left by a previous failed run."
    run rm -rf "$TARGET"
  elif [ -e "$TARGET" ] && [ -n "$(ls -A "$TARGET" 2>/dev/null)" ]; then
    die "$TARGET exists and is not empty (not a git checkout). Remove it or use --dir."
  fi
  run mkdir -p "$(dirname "$TARGET")"
  if [ "$DRY_RUN" -eq 1 ]; then
    printf '[dry-run] shallow sparse fetch of %s at %s (without docs/ and examples/)\n' \
      "$SADTALKER_URL" "$SADTALKER_REF"
  else
    clone_sadtalker
  fi
fi

# --- 4. Virtual environment ------------------------------------------------------------
# SadTalker's pinned dependencies (numpy, scipy, scikit-image, basicsr...) have no
# wheels for Python >= 3.12, so the venv uses CPython 3.11, as upstream's
# scripts/setup-py311.sh does. uv downloads 3.11 when the system has none.
READY_MARK="$TARGET/.venv/.record-meu-ready"
SADTALKER_PYVER="3.11"
HAVE_UV=0; command -v uv >/dev/null 2>&1 && HAVE_UV=1

py_minor() { "$1" -c 'import sys; print("%d.%d" % sys.version_info[:2])' 2>/dev/null; }

step "Create the virtual environment in $TARGET/.venv (Python $SADTALKER_PYVER)"
if [ -x "$VENV_PY" ] && [ "$(py_minor "$VENV_PY")" = "$SADTALKER_PYVER" ]; then
  echo "Already exists (Python $SADTALKER_PYVER), keeping it."
else
  if [ -x "$VENV_PY" ]; then
    [ -f "$READY_MARK" ] && die "$TARGET/.venv uses Python $(py_minor "$VENV_PY"), not $SADTALKER_PYVER. Remove it and rerun."
    echo "Removing the unfinished venv with Python $(py_minor "$VENV_PY") (SadTalker needs $SADTALKER_PYVER)."
    run rm -rf "$TARGET/.venv"
  fi
  if [ "$HAVE_UV" -eq 1 ]; then
    run uv venv --seed --python "$SADTALKER_PYVER" "$TARGET/.venv"
  elif [ "$(py_minor "$PYTHON")" = "$SADTALKER_PYVER" ]; then
    run "$PYTHON" -m venv "$TARGET/.venv"
  elif command -v "python$SADTALKER_PYVER" >/dev/null 2>&1; then
    run "python$SADTALKER_PYVER" -m venv "$TARGET/.venv"
  else
    die "SadTalker needs Python $SADTALKER_PYVER. Install uv (https://docs.astral.sh/uv/) or python$SADTALKER_PYVER, or set PYTHON=/path/to/python$SADTALKER_PYVER."
  fi
fi

# --- 5. Dependencies -------------------------------------------------------------------
# Downloads retry and wait longer on slow links. uv (parallel, resumes on retry) is used
# when present, else pip.
export UV_HTTP_TIMEOUT="${UV_HTTP_TIMEOUT:-300}" UV_HTTP_RETRIES="${UV_HTTP_RETRIES:-10}"
pip_install() {
  if [ "$HAVE_UV" -eq 1 ]; then
    run uv pip install --python "$VENV_PY" "$@"
  else
    run "$VENV_PY" -m pip install --retries 10 --timeout 120 --resume-retries 10 "$@"
  fi
}

# requirements-py311.txt pins the CUDA torch build and the nvidia-* / triton wheels
# (several GB). Those lines are dropped; torch comes from the PyTorch index chosen above.
TORCH_PINS=(torch==2.8.0 torchvision==0.23.0 torchaudio==2.8.0)
REQS_FILTERED="$TARGET/.venv/requirements-record-meu.txt"
BASICSR_REQ="$(grep -m1 '^basicsr @' "$TARGET/requirements.txt" 2>/dev/null || true)"

if [ -f "$READY_MARK" ]; then
  step "Dependencies"
  echo "Already installed, keeping them (remove $READY_MARK to reinstall)."
else
  step "Install PyTorch ($DEVICE build: ${TORCH_PINS[*]})"
  if [ "$HAVE_UV" -eq 0 ]; then  # --resume-retries needs pip >= 25.1
    run "$VENV_PY" -m pip install --retries 10 --timeout 120 --upgrade "pip>=25.1"
  fi
  pip_install "${TORCH_PINS[@]}" --index-url "$TORCH_INDEX"

  step "Install SadTalker requirements (requirements-py311.txt, without torch/CUDA pins)"
  if [ "$DRY_RUN" -eq 1 ]; then
    echo "[dry-run] filter $TARGET/requirements-py311.txt -> $REQS_FILTERED"
  else
    [ -f "$TARGET/requirements-py311.txt" ] || die "$TARGET/requirements-py311.txt is missing (SADTALKER_REF too old?)"
    [ -n "$BASICSR_REQ" ] || die "no 'basicsr @' line in $TARGET/requirements.txt"
    grep -vE '^(torch|torchvision|torchaudio|triton|nvidia-)' "$TARGET/requirements-py311.txt" \
      > "$REQS_FILTERED"
  fi
  # BasicSR (patched upstream revision) imports torch in setup.py: build it without
  # isolation, against the torch installed above, without the CUDA extensions.
  pip_install setuptools==80.10.2 wheel==0.48.0 cython==3.3.2
  export BASICSR_EXT=False
  pip_install --no-build-isolation "${BASICSR_REQ:-basicsr}"
  pip_install -r "$REQS_FILTERED"
  run "$VENV_PY" -c "import torch, torchvision, basicsr, face_alignment, safetensors; print('torch', torch.__version__)"
  run touch "$READY_MARK"
fi

# --- 6. Checkpoints --------------------------------------------------------------------
step "Download checkpoints into $TARGET/checkpoints"
run mkdir -p "$TARGET/checkpoints"

download() {  # download URL DEST
  local url="$1" dest="$2"
  if [ -s "$dest" ]; then
    echo "Already present: $(basename "$dest")"
    return
  fi
  if [ "$DRY_RUN" -eq 1 ]; then
    printf '[dry-run] download %s -> %s\n' "$url" "$dest"
    return
  fi
  echo "Downloading $(basename "$dest")"
  # Resume the partial file after every failure (connection reset, timeout) instead of
  # restarting a multi-hundred-MB download from zero. Rerunning the script also resumes.
  local attempt ok=0
  for attempt in $(seq 1 30); do
    if command -v curl >/dev/null 2>&1; then
      curl -fL -C - --connect-timeout 30 --speed-limit 1000 --speed-time 60 \
        -o "$dest.part" "$url" && ok=1
    else
      wget -c -T 60 -O "$dest.part" "$url" && ok=1
    fi
    [ "$ok" -eq 1 ] && break
    # 416/33: the .part file is already complete, the server refuses a resume past the end.
    echo "Download interrupted (attempt $attempt/30), resuming in 10 s..." >&2
    sleep 10
  done
  [ "$ok" -eq 1 ] || die "could not download $url. Rerun the script to resume."
  mv "$dest.part" "$dest"
}

for name in "${WEIGHTS[@]}"; do
  download "$RELEASE_URL/$name" "$TARGET/checkpoints/$name"
done
echo "Skipped (not needed by default inference, do not redistribute): legacy checkpoints,"
echo "GFPGAN and facexlib enhancer weights."

# --- Done ------------------------------------------------------------------------------
step "Done"
if [ "$DRY_RUN" -eq 1 ]; then
  echo "Dry run finished. Nothing was changed."
else
  echo "SadTalker is installed in $TARGET."
fi
echo "Use it with: speaker_engine = \"ai\" (speaker_ai_path = \"tools/SadTalker\")."
