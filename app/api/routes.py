"""HTTP API routes.

Two public endpoints:

* ``GET /health``  -> ``{"status": "ok"}``
* ``POST /decide`` -> the decision for one banking event
"""

from __future__ import annotations

import asyncio
from typing import Any, Dict, Optional

from fastapi import APIRouter, Request, Response
from fastapi.responses import JSONResponse

from app.config import (
    ERR_PAYLOAD_MISMATCH,
    ERR_STALE_SEQUENCE,
    ERR_VALIDATION,
    HTTP_TIMEOUT_SECONDS,
)
from app.core.event_processor import EventProcessor
from app.core.event_sequencer import EventSequencer, canonical_payload
from app.core.session_manager import SessionManager
from app.core.validator import validate_event

router = APIRouter()

# Injected by the application factory.
sessions: SessionManager = SessionManager()
sequencers: Dict[str, EventSequencer] = {}


def _error(status: int, code: str, message: str = "") -> JSONResponse:
    body: Dict[str, Any] = {"error": code}
    if message:
        body["message"] = message
    return JSONResponse(status_code=status, content=body)


def _sequencer_for(session_id: str, state) -> EventSequencer:
    """Return the per-session sequencer, creating it if needed."""
    sequencer = sequencers.get(session_id)
    if sequencer is None or sequencer.state is not state:
        sequencer = EventSequencer(state)
        sequencers[session_id] = sequencer
    return sequencer


@router.get("/health")
async def health() -> JSONResponse:
    return JSONResponse(status_code=200, content={"status": "ok"})


@router.post("/decide")
async def decide(request: Request) -> Response:
    try:
        raw = await request.json()
    except Exception:
        return _error(400, ERR_VALIDATION, "request body must be valid JSON")

    event, error = validate_event(raw)
    if error is not None:
        code, message = error
        return _error(400, code, message)

    session_id = event["session_id"]
    seq = int(event["seq"])

    # The session lock is released while a buffered event waits, so a
    # predecessor can be processed concurrently.
    lock = sessions.lock_for(session_id)

    while True:
        async with lock:
            state = sessions.get(session_id)
            if event["type"] == "SESSION_START":
                # SESSION_START initialises a night.  If the session already
                # exists it is reset so that the new night starts clean.
                if state is None:
                    state = sessions.create(session_id)
                else:
                    state = sessions.reset(session_id)
                sequencers.pop(session_id, None)
            elif state is None:
                return _error(
                    404,
                    "UNKNOWN_SESSION",
                    f"session {session_id!r} has not been started",
                )

            sequencer = _sequencer_for(session_id, state)
            outcome = await sequencer.submit(event)
            action = outcome["action"]

            if action == "duplicate":
                return JSONResponse(status_code=200, content=outcome["response"])

            if action == "mismatch":
                return _error(
                    409,
                    ERR_PAYLOAD_MISMATCH,
                    f"seq {seq} was already processed with a different payload",
                )

            if action == "buffer":
                # Wait outside the lock for the missing predecessor.
                pass
            else:
                response_body = _process_and_store(state, event)
                sequencer.notify()
                return JSONResponse(status_code=200, content=response_body)

        # ---- buffered: wait for the predecessor ------------------------
        response = await sequencer.wait_for(seq, timeout=HTTP_TIMEOUT_SECONDS)
        if response is not None:
            return JSONResponse(status_code=200, content=response)

        # The wait timed out.  Retry the submission; the gap watchdog may
        # have abandoned the slot in the meantime.
        async with lock:
            state = sessions.get(session_id)
            if state is None:
                return _error(
                    404, "UNKNOWN_SESSION", f"session {session_id!r} is gone"
                )
            sequencer = _sequencer_for(session_id, state)
            outcome = await sequencer.submit(event)
            action = outcome["action"]
            if action == "duplicate":
                return JSONResponse(status_code=200, content=outcome["response"])
            if action == "mismatch":
                return _error(
                    409,
                    ERR_PAYLOAD_MISMATCH,
                    f"seq {seq} was already processed with a different payload",
                )
            if action == "process":
                response_body = _process_and_store(state, event)
                sequencer.notify()
                return JSONResponse(status_code=200, content=response_body)

        return _error(
            408,
            ERR_STALE_SEQUENCE,
            f"timed out waiting for seq {seq}",
        )


def _process_and_store(state, event: Dict[str, Any]) -> Dict[str, Any]:
    """Process one event and store the original response for replay."""
    processor = EventProcessor(state)
    response_body = processor.process(event)
    seq = int(event["seq"])
    state.processed[seq] = {
        "payload": canonical_payload(event),
        "response": response_body,
    }
    state.next_seq = seq + 1
    state.last_processed_seq = seq

    # Drain any buffered successors that are now in order.
    sequencer = sequencers.get(state.session_id)
    if sequencer is not None:
        for buffered in sequencer.take_ready():
            buffered_body = processor.process(buffered)
            buffered_seq = int(buffered["seq"])
            state.processed[buffered_seq] = {
                "payload": canonical_payload(buffered),
                "response": buffered_body,
            }
            state.next_seq = buffered_seq + 1
            state.last_processed_seq = buffered_seq
        sequencer.notify()

    return response_body
