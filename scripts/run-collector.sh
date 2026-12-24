#!/bin/sh
set -eu

ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
cd "$ROOT"

if [ ! -x .venv/bin/python ]; then
    echo "Project virtual environment not found. Run: python3 -m venv .venv && .venv/bin/python -m pip install -r requirements.txt" >&2
    exit 1
fi

echo "Starting TickerTradeLab collector only (runs independently of the web app)."

if [ "$(uname -s)" = "Darwin" ] && [ "${TICKERTALK_NO_CAFFEINATE:-0}" != "1" ] && command -v caffeinate >/dev/null 2>&1; then
    exec caffeinate -i .venv/bin/python -m scripts.run_paper_trader "$@"
fi

exec .venv/bin/python -m scripts.run_paper_trader "$@"
