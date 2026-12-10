"""Shared pytest fixtures for the Night Watch test suite."""

from __future__ import annotations

import os
import sys

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.api import routes  # noqa: E402
from app.core.session_manager import SessionManager  # noqa: E402


@pytest.fixture()
def client():
    routes.sessions = SessionManager()
    with TestClient(routes.router and routes.app) as test_client:
        yield test_client


@pytest.fixture()
def app_client():
    from app.main import create_app

    application = create_app()
    with TestClient(application) as test_client:
        yield test_client
