#!/usr/bin/env bash
#
# Night Watch - keep the public service alive.
#
# Runs the API server and the HTTPS tunnel under a supervision loop.  If
# either process exits, it is restarted automatically.
#
# Usage:
#   ./keep_alive.sh start    start the supervised server + tunnel
#   ./keep_alive.sh stop     stop everything
#   ./keep_alive.sh status   show what is running
#
set -uo pipefail

cd "$(dirname "$0")"
PROJECT_DIR="$(pwd)"

PORT="${PORT:-8000}"
VENV="${VENV:-$PROJECT_DIR/.venv}"
PYTHON="$VENV/bin/python"
LOG_DIR="${LOG_DIR:-/tmp}"
RUN_DIR="${RUN_DIR:-/tmp/night-watch}"
TUNNEL_LOG="${LOG_DIR}/night-watch-tunnel.log"
SCRIPT="$PROJECT_DIR/keep_alive.sh"

mkdir -p "$RUN_DIR"

is_running() {
    [ -f "$1" ] && kill -0 "$(cat "$1")" 2>/dev/null
}

start_server() {
    if is_running "${RUN_DIR}/server.pid"; then
        echo "==> Server already running (pid $(cat "${RUN_DIR}/server.pid"))"
        return
    fi
    echo "==> Starting the API server on port ${PORT}"
    setsid nohup "$PYTHON" -m uvicorn app.main:app \
        --host 0.0.0.0 --port "$PORT" --workers 1 \
        > "${LOG_DIR}/night-watch-server.log" 2>&1 < /dev/null &
    echo $! > "${RUN_DIR}/server.pid"
    sleep 3
    curl -s -m 10 "http://127.0.0.1:${PORT}/health" && echo
}

start_tunnel() {
    if is_running "${RUN_DIR}/tunnel.pid"; then
        echo "==> Tunnel already running (pid $(cat "${RUN_DIR}/tunnel.pid"))"
        return
    fi
    echo "==> Starting the HTTPS tunnel"
    setsid nohup ssh -o StrictHostKeyChecking=no \
        -o UserKnownHostsFile=/dev/null \
        -o ServerAliveInterval=30 \
        -o ServerAliveCountMax=3 \
        -o ExitOnForwardFailure=yes \
        -R "80:localhost:${PORT}" \
        nokey@localhost.run > "$TUNNEL_LOG" 2>&1 < /dev/null &
    echo $! > "${RUN_DIR}/tunnel.pid"
    sleep 20
    grep -oE "https://[a-z0-9.-]+\.[a-z.]+" "$TUNNEL_LOG" | tail -1 || true
}

start_supervisor() {
    if is_running "${RUN_DIR}/supervisor.pid"; then
        echo "==> Supervisor already running (pid $(cat "${RUN_DIR}/supervisor.pid"))"
        return
    fi
    echo "==> Starting the supervisor"
    setsid nohup "$SCRIPT" supervise > "${LOG_DIR}/night-watch-supervisor.log" 2>&1 < /dev/null &
    echo $! > "${RUN_DIR}/supervisor.pid"
}

supervise() {
    while true; do
        if ! is_running "${RUN_DIR}/server.pid"; then
            echo "[$(date -Is)] server down - restarting"
            start_server
        fi
        if ! is_running "${RUN_DIR}/tunnel.pid"; then
            echo "[$(date -Is)] tunnel down - restarting"
            start_tunnel
        fi
        sleep 15
    done
}

stop_all() {
    for name in supervisor tunnel server; do
        pid_file="${RUN_DIR}/${name}.pid"
        if [ -f "$pid_file" ]; then
            pid="$(cat "$pid_file")"
            kill "$pid" 2>/dev/null && echo "==> Stopped ${name} (pid ${pid})"
            rm -f "$pid_file"
        fi
    done
    pkill -f "localhost.run" 2>/dev/null
    pkill -f "uvicorn app.main:app" 2>/dev/null
}

status() {
    for name in supervisor server tunnel; do
        pid_file="${RUN_DIR}/${name}.pid"
        if is_running "$pid_file"; then
            echo "  ${name}: running (pid $(cat "$pid_file"))"
        else
            echo "  ${name}: stopped"
        fi
    done
    echo -n "  local health: "
    curl -s -m 5 "http://127.0.0.1:${PORT}/health" || echo "unreachable"
    echo
}

case "${1:-start}" in
    start)
        start_server
        start_tunnel
        start_supervisor
        ;;
    supervise)
        supervise
        ;;
    stop) stop_all ;;
    status) status ;;
    *)
        echo "Usage: $0 [start|stop|status]" >&2
        exit 1
        ;;
esac
