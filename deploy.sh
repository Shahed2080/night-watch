#!/usr/bin/env bash
#
# Night Watch - expose the local server on a public HTTPS URL.
#
# Usage:
#   ./deploy.sh tunnel      start the server and a public HTTPS tunnel
#   ./deploy.sh serve       start the server only
#
# The tunnel uses localhost.run over SSH, which needs no account.
#
set -euo pipefail

cd "$(dirname "$0")"

PORT="${PORT:-8000}"
VENV="${VENV:-.venv}"
PYTHON="$VENV/bin/python"
LOG_DIR="${LOG_DIR:-/tmp}"

if [ ! -x "$PYTHON" ]; then
    echo "==> Creating virtual environment in $VENV"
    python3 -m venv "$VENV"
    "$VENV/bin/pip" install --upgrade pip
    "$VENV/bin/pip" install -r requirements.txt
fi

start_server() {
    echo "==> Starting the server on port ${PORT}"
    "$PYTHON" -m uvicorn app.main:app --host 0.0.0.0 --port "$PORT" --workers 1 \
        > "${LOG_DIR}/night-watch-server.log" 2>&1 &
    echo $! > "${LOG_DIR}/night-watch-server.pid"
    sleep 3
    curl -s -m 10 "http://127.0.0.1:${PORT}/health" && echo
}

start_tunnel() {
    echo "==> Starting the public HTTPS tunnel"
    ssh -o StrictHostKeyChecking=no \
        -o UserKnownHostsFile=/dev/null \
        -o ServerAliveInterval=30 \
        -o ExitOnForwardFailure=yes \
        -R "80:localhost:${PORT}" \
        nokey@localhost.run > "${LOG_DIR}/night-watch-tunnel.log" 2>&1 &
    echo $! > "${LOG_DIR}/night-watch-tunnel.pid"
    sleep 20
    echo "==> Tunnel log:"
    grep -oE "https://[a-z0-9.-]+\.[a-z.]+" "${LOG_DIR}/night-watch-tunnel.log" | tail -1 || true
    tail -3 "${LOG_DIR}/night-watch-tunnel.log"
}

case "${1:-tunnel}" in
    serve) start_server ;;
    tunnel) start_server; start_tunnel ;;
    *)
        echo "Usage: $0 [tunnel|serve]" >&2
        exit 1
        ;;
esac
