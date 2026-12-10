"""Event sequencing.

Per-session ordering with gap timeout, buffering of future events and
stale-sequence detection.

Behaviour
---------
* ``seq`` is the authoritative order.
* An event whose ``seq`` equals the next expected slot is processed
  immediately.
* An event with ``seq`` ahead of the next expected slot is buffered and its
  HTTP request *waits* (up to the 8 second HTTP timeout) for the missing
  predecessor to arrive.
* If the gap is still open after the 1500 ms gap timeout, the missing
  sequence slot is abandoned and the buffered events are released.
* An event whose ``seq`` was already processed is a duplicate: the original
  response is replayed, or ``PAYLOAD_MISMATCH`` when the payload differs.

The waiter never holds the session lock while sleeping, so concurrent
requests for the same session cannot deadlock.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any, Dict, List, Optional

from app.config import GAP_TIMEOUT_MS, HTTP_TIMEOUT_SECONDS


def canonical_payload(event: Dict[str, Any]) -> str:
    """Stable serialisation used for duplicate/mismatch detection."""
    return json.dumps(event, sort_keys=True, separators=(",", ":"), default=str)


class EventSequencer:
    """Orders events inside one session.

    One sequencer instance is kept per session so that waiters can be woken
    as soon as a sequence slot is filled.
    """

    def __init__(self, state) -> None:
        self.state = state
        self._condition = asyncio.Condition()
        self._gap_task: Optional[asyncio.Task] = None

    # ------------------------------------------------------------------
    async def submit(self, event: Dict[str, Any]) -> Dict[str, Any]:
        """Submit an event.

        Returns a dict with ``action`` being one of:

        * ``process`` - the event is ready to be handled now
        * ``buffer``  - the event was buffered; ``wait`` says whether the
          caller should wait for it to be processed
        * ``duplicate`` / ``mismatch``
        """
        seq = int(event["seq"])
        state = self.state
        payload = canonical_payload(event)

        async with self._condition:
            # ---- already processed -------------------------------------
            if seq in state.processed:
                original = state.processed[seq]
                if original["payload"] == payload:
                    return {"action": "duplicate", "response": original["response"]}
                return {
                    "action": "mismatch",
                    "response": {
                        "error": "PAYLOAD_MISMATCH",
                        "message": (
                            f"seq {seq} was already processed with a different payload"
                        ),
                    },
                }

            # ---- abandoned (timed out) slot ----------------------------
            if seq in state.abandoned_seqs:
                original = state.processed.get(seq)
                if original is not None and original["payload"] == payload:
                    return {"action": "duplicate", "response": original["response"]}
                return {
                    "action": "mismatch",
                    "response": {
                        "error": "PAYLOAD_MISMATCH",
                        "message": (
                            f"seq {seq} was already processed with a different payload"
                        ),
                    },
                }

            # ---- future event -> buffer --------------------------------
            if seq > state.next_seq:
                state.buffer[seq] = event
                self._ensure_gap_timer()
                self._condition.notify_all()
                return {"action": "buffer", "wait": True, "seq": seq}

            # ---- current slot ------------------------------------------
            return {"action": "process", "response": None, "seq": seq}

    # ------------------------------------------------------------------
    async def wait_for(
        self, seq: int, timeout: float = HTTP_TIMEOUT_SECONDS
    ) -> Optional[Dict[str, Any]]:
        """Wait until ``seq`` has been processed.

        Returns the stored response, or ``None`` on timeout.
        """
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        async with self._condition:
            while seq not in self.state.processed:
                remaining = deadline - loop.time()
                if remaining <= 0:
                    return None
                try:
                    await asyncio.wait_for(self._condition.wait(), timeout=remaining)
                except asyncio.TimeoutError:
                    return None
            return self.state.processed[seq].get("response")

    def notify(self) -> None:
        """Wake up any waiters (called after a slot is filled)."""
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        loop.call_soon(self._notify_nowait)

    def _notify_nowait(self) -> None:
        async def _do() -> None:
            async with self._condition:
                self._condition.notify_all()

        try:
            asyncio.get_running_loop().create_task(_do())
        except RuntimeError:
            pass

    # ------------------------------------------------------------------
    def take_ready(self) -> List[Dict[str, Any]]:
        """Pop every buffered event that is now in order."""
        ready: List[Dict[str, Any]] = []
        while self.state.next_seq in self.state.buffer:
            ready.append(self.state.buffer.pop(self.state.next_seq))
        return ready

    def has_buffered(self) -> bool:
        return bool(self.state.buffer)

    # ------------------------------------------------------------------
    def _ensure_gap_timer(self) -> None:
        if self._gap_task is not None and not self._gap_task.done():
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        self._gap_task = loop.create_task(self._gap_watchdog())

    async def _gap_watchdog(self) -> None:
        """Abandon a missing sequence slot after the gap timeout."""
        try:
            await asyncio.sleep(GAP_TIMEOUT_MS / 1000.0)
        except asyncio.CancelledError:
            return

        async with self._condition:
            state = self.state
            # If the expected slot is still missing and something is buffered,
            # abandon the gap so buffered events can be processed.
            if state.next_seq not in state.processed and state.buffer:
                state.abandoned_seqs.add(state.next_seq)
                state.next_seq += 1
            self._condition.notify_all()

    def cancel(self) -> None:
        if self._gap_task is not None and not self._gap_task.done():
            self._gap_task.cancel()
        self._gap_task = None
