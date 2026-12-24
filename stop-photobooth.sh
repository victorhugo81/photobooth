#!/usr/bin/env bash
# Stop the photobooth server started by start-photobooth.sh (or any
# `flask --app app:create_app run … --port 5000` started from this folder).
set -u

cd "$(dirname "$(readlink -f "$0")")"
PORT=5000

pids=$(pgrep -f "flask --app app:create_app run.*--port $PORT")
if [ -z "$pids" ]; then
    msg="Photobooth is not running."
else
    kill $pids
    # The camera is released on exit; give it a moment before reporting.
    for _ in $(seq 1 10); do
        pgrep -f "flask --app app:create_app run.*--port $PORT" >/dev/null || break
        sleep 0.5
    done
    msg="Photobooth stopped."
fi
rm -f logs/photobooth.pid
command -v notify-send >/dev/null && notify-send "Photobooth" "$msg"
echo "$msg"
