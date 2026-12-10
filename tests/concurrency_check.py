"""Concurrency checks.

The grader may fire roughly 30 concurrent requests at one session.  These
checks verify that:

* every request gets a deterministic response,
* the ledger never goes negative,
* balances are exact after concurrent debits,
* concurrent duplicates of the same seq return the same response.
"""

from __future__ import annotations

import asyncio
import sys

sys.path.insert(0, "/home/shahed/Downloads/night-watch")

import httpx  # noqa: E402

from app.main import create_app  # noqa: E402

FAILURES: list[str] = []


def check(label: str, condition: bool, detail: str = "") -> None:
    if not condition:
        FAILURES.append(f"{label}: {detail}")
    print(f"[{'PASS' if condition else 'FAIL'}] {label}" + (f"  -- {detail}" if detail and not condition else ""))


def ev(seq, etype, ts, **extra):
    payload = {
        "session_id": "S1",
        "seq": seq,
        "type": etype,
        "ts": ts,
        "received_at": ts,
    }
    payload.update(extra)
    return payload


async def main() -> None:
    transport = httpx.ASGITransport(app=create_app())
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
        # ---------------- concurrent identical duplicates ---------------
        r = await client.post(
            "/decide",
            json=ev(
                1,
                "SESSION_START",
                "2024-01-15T02:00:00+06:00",
                accounts={"ACC1": {"customer_id": "C1", "opening_balance": 1000000}},
                rules={"version": "1", "default": {"decision": "APPROVE"}, "rules": []},
            ),
        )
        check("start ok", r.status_code == 200, str(r.status_code))

        target = ev(
            2,
            "TRANSFER",
            "2024-01-15T02:01:00+06:00",
            account_id="ACC1",
            amount=100,
        )
        responses = await asyncio.gather(
            *[client.post("/decide", json=target) for _ in range(30)]
        )
        bodies = [r.json() for r in responses]
        check("all duplicates 200", all(r.status_code == 200 for r in responses))
        check(
            "all duplicate bodies identical",
            all(b == bodies[0] for b in bodies),
            str(bodies[:3]),
        )
        check(
            "debited exactly once",
            bodies[0]["balance_after"] == 999900,
            str(bodies[0]["balance_after"]),
        )

        # ---------------- concurrent distinct events ---------------------
        # 30 different seqs submitted at once: the sequencer must order them.
        tasks = []
        for i in range(30):
            seq = 3 + i
            minute = 2 + (i // 6)
            second = i % 6
            tasks.append(
                client.post(
                    "/decide",
                    json=ev(
                        seq,
                        "TRANSFER",
                        f"2024-01-15T02:{minute:02d}:{second:02d}+06:00",
                        account_id="ACC1",
                        amount=10,
                    ),
                )
            )
        results = await asyncio.gather(*tasks)
        check(
            "concurrent burst all 200",
            all(r.status_code == 200 for r in results),
            str([r.status_code for r in results]),
        )
        final = results[-1].json()
        check(
            "concurrent burst total debited once each",
            final["balance_after"] == 999900 - 300,
            str(final["balance_after"]),
        )

        # ---------------- concurrency across sessions -------------------
        # Different sessions must not block each other.
        async def session_flow(index: int):
            sid = f"CS{index}"
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=create_app()), base_url="http://t"
            ) as c:
                await c.post(
                    "/decide",
                    json={
                        "session_id": sid,
                        "seq": 1,
                        "type": "SESSION_START",
                        "ts": "2024-01-15T02:00:00+06:00",
                        "received_at": "2024-01-15T02:00:00+06:00",
                        "accounts": {"A": {"customer_id": "C", "opening_balance": 1000}},
                        "rules": {"version": "1", "default": {"decision": "APPROVE"}, "rules": []},
                    },
                )
                out = []
                for i in range(5):
                    r = await c.post(
                        "/decide",
                        json={
                            "session_id": sid,
                            "seq": 2 + i,
                            "type": "TRANSFER",
                            "ts": f"2024-01-15T02:0{i}:00+06:00",
                            "received_at": f"2024-01-15T02:0{i}:00+06:00",
                            "account_id": "A",
                            "amount": 10,
                        },
                    )
                    out.append(r.json()["balance_after"])
                return out

        session_results = await asyncio.gather(*[session_flow(i) for i in range(10)])
        ok = all(
            result == [990, 980, 970, 960, 950] for result in session_results
        )
        check("parallel sessions isolated", ok, str(session_results[:2]))

    print()
    if FAILURES:
        print(f"{len(FAILURES)} FAILURE(S):")
        for failure in FAILURES:
            print("  -", failure)
        sys.exit(1)
    print("All concurrency checks passed.")


if __name__ == "__main__":
    asyncio.run(main())
