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
CUDA_INDEX="${TORCH_CUDA_INDEX:-https://download.pytorch.org/whl/cu121}"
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
step "Clone SadTalker (upstream) into $TARGET"
if [ -d "$TARGET/.git" ]; then
  echo "Already cloned, keeping it."
elif [ -e "$TARGET" ] && [ -n "$(ls -A "$TARGET" 2>/dev/null)" ]; then
  die "$TARGET exists and is not empty (not a git checkout). Remove it or use --dir."
else
  run mkdir -p "$(dirname "$TARGET")"
  run git clone "$SADTALKER_URL" "$TARGET"
  run git -C "$TARGET" checkout --quiet "$SADTALKER_REF"
fi

# --- 4. Virtual environment ------------------------------------------------------------
step "Create the virtual environment in $TARGET/.venv"
if [ -x "$VENV_PY" ]; then
  echo "Already exists, keeping it."
else
  run "$PYTHON" -m venv "$TARGET/.venv"
fi

# --- 5. Dependencies -------------------------------------------------------------------
step "Install PyTorch ($DEVICE build)"
run "$VENV_PY" -m pip install --upgrade pip
run "$VENV_PY" -m pip install torch torchvision torchaudio --index-url "$TORCH_INDEX"

step "Install SadTalker requirements"
run "$VENV_PY" -m pip install -r "$TARGET/requirements.txt"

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
  if command -v curl >/dev/null 2>&1; then
    curl -fL --retry 3 -o "$dest.part" "$url"
  else
    wget -O "$dest.part" "$url"
  fi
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
