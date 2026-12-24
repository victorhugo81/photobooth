#!/usr/bin/env bash
# Start the photobooth server (if it isn't already running) and open it in the
# browser. Made for a desktop launcher: the server runs in the background and
# logs to logs/photobooth.log. Stop it with stop-photobooth.sh.
set -u

cd "$(dirname "$(readlink -f "$0")")"
# Desktop launchers don't read ~/.bashrc, so add uv's usual install folders.
export PATH="$HOME/.local/bin:$HOME/.cargo/bin:$PATH"

PORT=5000
URL="http://127.0.0.1:$PORT/"
LOG="logs/photobooth.log"
PIDFILE="logs/photobooth.pid"
mkdir -p logs

notify() {
    command -v notify-send >/dev/null && notify-send "Photobooth" "$1"
    echo "$1"
}

is_up() { curl -s -o /dev/null --max-time 2 "$URL"; }

if ! is_up; then
    if ! command -v uv >/dev/null; then
        notify "uv not found — install it first (see README)."
        exit 1
    fi
    notify "Starting photobooth…"
    PYTHONUNBUFFERED=1 nohup uv run flask --app app:create_app run \
        --host 0.0.0.0 --port "$PORT" >"$LOG" 2>&1 &
    echo $! >"$PIDFILE"

    # Wait up to 90 s (the camera and R2 restore can take a while on a Pi).
    for _ in $(seq 1 90); do
        is_up && break
        if ! kill -0 "$(cat "$PIDFILE")" 2>/dev/null; then
            notify "Photobooth failed to start — see $PWD/$LOG"
            exit 1
        fi
        sleep 1
    done
    if ! is_up; then
        notify "Photobooth is taking too long to start — see $PWD/$LOG"
        exit 1
    fi
fi

xdg-open "$URL" >/dev/null 2>&1 &
