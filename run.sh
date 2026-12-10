#!/usr/bin/env bash
#
# Night Watch - local development and test runner.
#
# Usage:
#   ./run.sh            start the server on port 8000
#   ./run.sh test       run the pytest suite
#   ./run.sh docker     build and run the Docker image
#
set -euo pipefail

cd "$(dirname "$0")"

VENV="${VENV:-.venv}"
PYTHON="$VENV/bin/python"
HOST="${HOST:-0.0.0.0}"
PORT="${PORT:-8000}"

# Create the virtual environment on first run.
if [ ! -x "$PYTHON" ]; then
    echo "==> Creating virtual environment in $VENV"
    python3 -m venv "$VENV"
    "$VENV/bin/pip" install --upgrade pip
    "$VENV/bin/pip" install -r requirements.txt
fi

case "${1:-serve}" in
    test)
        echo "==> Running the test suite"
        "$PYTHON" -m pytest
        ;;
    docker)
        echo "==> Building the Docker image"
        docker build -t night-watch:latest .
        echo "==> Starting the container"
        docker run --rm -p "${PORT}:8000" --name night-watch night-watch:latest
        ;;
    serve)
        echo "==> Starting Night Watch on ${HOST}:${PORT}"
        # One worker: session state is held in process memory.
        exec "$VENV/bin/uvicorn" app.main:app --host "$HOST" --port "$PORT" --workers 1
        ;;
    *)
        echo "Usage: $0 [serve|test|docker]" >&2
        exit 1
        ;;
esac
