"""Session manager.

Owns every :class:`SessionState` and guarantees isolation between nights.  A
session is created lazily on ``SESSION_START``; a session's state is torn down
on ``SESSION_END`` after the final response has been produced.
"""

from __future__ import annotations

import asyncio
from typing import Dict, Optional

from app.core.state import SessionState


class SessionManager:
    """Registry of live sessions."""

    def __init__(self) -> None:
        self._sessions: Dict[str, SessionState] = {}
        self._locks: Dict[str, asyncio.Lock] = {}

    # ------------------------------------------------------------------
    def exists(self, session_id: str) -> bool:
        return session_id in self._sessions

    def get(self, session_id: str) -> Optional[SessionState]:
        return self._sessions.get(session_id)

    def lock_for(self, session_id: str) -> asyncio.Lock:
        """Per-session lock ensuring atomic processing of concurrent events."""
        lock = self._locks.get(session_id)
        if lock is None:
            lock = asyncio.Lock()
            self._locks[session_id] = lock
        return lock

    def create(self, session_id: str) -> SessionState:
        """Create a fresh session, replacing any previous one."""
        state = SessionState(session_id=session_id)
        self._sessions[session_id] = state
        return state

    def reset(self, session_id: str) -> SessionState:
        """Reset an existing session to a clean state."""
        state = self._sessions.get(session_id)
        if state is None:
            return self.create(session_id)
        fresh = SessionState(session_id=session_id)
        self._sessions[session_id] = fresh
        return fresh

    def remove(self, session_id: str) -> None:
        self._sessions.pop(session_id, None)
        self._locks.pop(session_id, None)

    def active_sessions(self) -> list:
        return sorted(self._sessions)

    def __len__(self) -> int:
        return len(self._sessions)
