"""FastAPI application factory for Night Watch."""

from __future__ import annotations

from fastapi import FastAPI

from app.api import routes
from app.core.session_manager import SessionManager


def create_app() -> FastAPI:
    app = FastAPI(
        title="Night Watch",
        description="Real-time banking fraud detection and transaction decision engine.",
        version="1.0.0",
    )

    # A single shared session registry for the process.
    routes.sessions = SessionManager()
    routes.sequencers = {}
    app.state.sessions = routes.sessions

    app.include_router(routes.router)

    return app


app = create_app()
