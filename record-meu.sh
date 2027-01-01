#!/usr/bin/env bash
# Run recmeu.py, using the project's virtualenv when there is one.
# All arguments are passed through (scenario file, --run, --help...).
set -euo pipefail

DIR="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")" && pwd)"

if [ -x "$DIR/.venv/bin/python" ]; then
    PYTHON="$DIR/.venv/bin/python"
else
    PYTHON="${PYTHON:-python3}"
fi

export RECMEU_HOME="${RECMEU_HOME:-$DIR}"
exec "$PYTHON" "$DIR/recmeu.py" "$@"
