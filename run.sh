#!/usr/bin/env bash
# One command from this folder: ./run.sh
# Extra flags are passed through, for example:
#   ./run.sh --no-mine --p2p-port 9475 --api-port 9476 --seeds 127.0.0.1:9473
set -euo pipefail
cd "$(dirname "$0")"

PY="python3"
if [[ ! -d .venv ]]; then
  if python3 -m venv .venv; then
    :
  else
    echo "python3-venv is not installed; using python3 on PATH instead" >&2
    python3 -m pip install --user -q --only-binary=cryptography -r requirements.txt
  fi
fi
if [[ -d .venv ]]; then
  # shellcheck disable=SC1091
  source .venv/bin/activate
  python -m pip install -q --only-binary=cryptography -r requirements.txt
  PY="python"
fi

if [[ $# -eq 0 ]]; then
  exec "$PY" -m galjoen --mine
fi
exec "$PY" -m galjoen "$@"
