#!/bin/sh
set -eu

ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
cd "$ROOT"

if [ ! -x .venv/bin/python ]; then
    echo "Project virtual environment not found. Run: python3 -m venv .venv && .venv/bin/python -m pip install -r requirements.txt" >&2
    exit 1
fi

HOST="${HOST:-127.0.0.1}"
PORT="${PORT:-5001}"

RELOAD_FLAG="--reload"
case "$(printf '%s' "${TICKERTALK_WEB_RELOAD:-1}" | tr '[:upper:]' '[:lower:]')" in
    0|false|no|off)
        RELOAD_FLAG="--no-reload"
        ;;
esac

argc=$#
i=0
while [ "$i" -lt "$argc" ]; do
    arg=$1
    shift
    case "$arg" in
        --reload)
            RELOAD_FLAG="--reload"
            ;;
        --no-reload)
            RELOAD_FLAG="--no-reload"
            ;;
        *)
            set -- "$@" "$arg"
            ;;
    esac
    i=$((i + 1))
done

if [ "$RELOAD_FLAG" = "--reload" ]; then
    RELOAD_STATUS="on"
else
    RELOAD_STATUS="off"
fi

echo "Starting TickerTalk web app independently of the collector at http://${HOST}:${PORT}/ (auto-reload: ${RELOAD_STATUS})."
exec .venv/bin/python -m flask --app wsgi:app run --host "$HOST" --port "$PORT" "$RELOAD_FLAG" "$@"
