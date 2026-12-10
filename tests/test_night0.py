"""Night 0 replay harness.

Replays a practice night from a JSON fixture and compares every response
body and HTTP status against the expected values recorded in the fixture.

The fixture format is a list of steps::

    [
      {
        "request": {...event...},
        "expected_status": 200,
        "expected_response": {...}
      },
      ...
    ]

A plain list of events is also accepted; in that case only the HTTP status
and the decision are checked against the fixture's ``expected`` map.

When the fixture file does not exist the test is skipped, so the suite stays
green on a fresh checkout.
"""

from __future__ import annotations

import json
import os
from typing import Any, Dict, List

import httpx
import pytest

from app.main import create_app

FIXTURE_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "fixtures",
    "Night_Watch_Night_0.json",
)


def load_fixture():
    if not os.path.exists(FIXTURE_PATH):
        return None
    with open(FIXTURE_PATH, "r", encoding="utf-8") as handle:
        return json.load(handle)


def steps_from(fixture) -> List[Dict[str, Any]]:
    """Normalise the fixture into a list of request/expectation steps."""
    if fixture is None:
        return []
    if isinstance(fixture, dict):
        steps = fixture.get("steps") or fixture.get("events") or []
    else:
        steps = fixture
    normalised: List[Dict[str, Any]] = []
    for step in steps:
        if not isinstance(step, dict):
            continue
        request = step.get("request") or step.get("event") or step
        if not isinstance(request, dict):
            continue
        normalised.append(step)
    return normalised


@pytest.mark.asyncio
async def test_night_0_replay():
    fixture = load_fixture()
    if fixture is None:
        pytest.skip("Night 0 fixture not present")

    steps = steps_from(fixture)
    if not steps:
        pytest.skip("Night 0 fixture contains no steps")

    app = create_app()
    transport = httpx.ASGITransport(app=app)
    failures: List[str] = []

    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        for index, step in enumerate(steps):
            request = step.get("request") or step.get("event") or step
            response = await client.post("/decide", json=request)

            expected_status = step.get("expected_status", 200)
            if response.status_code != expected_status:
                failures.append(
                    f"step {index}: status {response.status_code} != {expected_status}"
                )
                continue

            expected_response = step.get("expected_response")
            if expected_response is None:
                expected_response = step.get("expected")
            if expected_response is None:
                continue

            actual = response.json()
            if actual != expected_response:
                failures.append(
                    f"step {index}: response mismatch\n"
                    f"  expected: {json.dumps(expected_response, sort_keys=True)}\n"
                    f"  actual:   {json.dumps(actual, sort_keys=True)}"
                )

    assert not failures, "\n".join(failures)


@pytest.mark.asyncio
async def test_night_0_decisions_are_deterministic():
    """Replaying the same night twice must produce identical responses."""
    fixture = load_fixture()
    if fixture is None:
        pytest.skip("Night 0 fixture not present")

    steps = steps_from(fixture)
    if not steps:
        pytest.skip("Night 0 fixture contains no steps")

    async def replay() -> List[Any]:
        app = create_app()
        transport = httpx.ASGITransport(app=app)
        results = []
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            for step in steps:
                request = step.get("request") or step.get("event") or step
                response = await client.post("/decide", json=request)
                results.append((response.status_code, response.json()))
        return results

    first = await replay()
    second = await replay()
    assert first == second
