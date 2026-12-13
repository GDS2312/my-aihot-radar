#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")" && pwd)"
PID_FILE="$ROOT_DIR/.radar.pid"
LOG_FILE="$ROOT_DIR/.radar.log"
PORT="${RADAR_PORT:-8798}"
HOST="${RADAR_HOST:-127.0.0.1}"

PYTHON_BIN="/opt/homebrew/bin/python3"
if [[ ! -x "$PYTHON_BIN" ]]; then
  PYTHON_BIN="$(command -v python3)"
fi

if [[ -f "$PID_FILE" ]]; then
  OLD_PID="$(cat "$PID_FILE" 2>/dev/null || true)"
  if [[ -n "$OLD_PID" ]] && kill -0 "$OLD_PID" 2>/dev/null; then
    echo "my-aihot-radar is already running (PID $OLD_PID) on http://$HOST:$PORT"
    exit 0
  fi
  rm -f "$PID_FILE"
fi

nohup "$PYTHON_BIN" "$ROOT_DIR/server.py" --host "$HOST" --port "$PORT" >>"$LOG_FILE" 2>&1 &
NEW_PID=$!
echo "$NEW_PID" > "$PID_FILE"

for _ in $(seq 1 30); do
  if curl -sf "http://$HOST:$PORT/api/health" >/dev/null 2>&1; then
    echo "my-aihot-radar started (PID $NEW_PID) -> http://$HOST:$PORT"
    exit 0
  fi
  sleep 0.2
done

echo "Failed to start my-aihot-radar; check $LOG_FILE" >&2
exit 1
