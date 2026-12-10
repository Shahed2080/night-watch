# Night Watch

Real-time banking fraud detection and transaction decision engine.

Night Watch receives banking events over HTTP, maintains per-session account
and customer history, evaluates natural-language fraud rules, and returns a
deterministic `APPROVE` / `HOLD` / `DECLINE` decision for every transaction.

## API

### `GET /health`

```json
{"status": "ok"}
```

### `POST /decide`

Accepts one banking event and returns its decision synchronously.

**Event envelope**

| Field | Type | Notes |
| --- | --- | --- |
| `session_id` | string | One simulated banking night |
| `seq` | int | Authoritative event order |
| `type` | string | See event types below |
| `ts` | string | `YYYY-MM-DDTHH:MM:SS+06:00` (Bangladesh Standard Time) |
| `received_at` | string | Network arrival time - **never** used for ordering |

**Event types**

`SESSION_START`, `SESSION_END`, `RULES_UPDATE`, `LOGIN`, `SIM_SWAP`,
`DEVICE_CHANGE`, `PASSWORD_RESET`, `BENEFICIARY_ADD`, `TRANSFER`,
`MFS_CASHOUT`, `CARD_TXN`, `BILL_PAY`, `SALARY_CREDIT`, `REMITTANCE_IN`,
`ANALYST_VERDICT`.

**Responses**

Non-money events:

```json
{"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []}
```

Money events:

```json
{
  "decision": "HOLD",
  "reason_codes": ["SOCIAL_ENGINEERING_SCAM"],
  "matched_rules": ["R_BIG"],
  "actions": ["HELD", "RESERVED"],
  "balance_after": 225000.0,
  "facts": {"amount": 60000.0, "failed_logins_24h": 3},
  "explanation": "Decision HOLD for amount 60000.00. ..."
}
```

**Error codes**

| Status | Body | When |
| --- | --- | --- |
| 400 | `{"error": "VALIDATION_ERROR", ...}` | Malformed event |
| 404 | `{"error": "UNKNOWN_SESSION", ...}` | Event before `SESSION_START` |
| 409 | `{"error": "PAYLOAD_MISMATCH", ...}` | Same `seq`, different payload |
| 408 | `{"error": "STALE_SEQUENCE", ...}` | Wait for the gap timed out |

## Architecture

```
app/
├── main.py                  FastAPI application factory
├── config.py                Timing and error-code constants
├── api/routes.py            GET /health, POST /decide
├── core/
│   ├── session_manager.py   One isolated SessionState per session_id
│   ├── event_processor.py   Applies one event to a session
│   ├── event_sequencer.py   Ordering, buffering, gap timeout
│   ├── validator.py         Envelope and per-type validation
│   └── state.py             Accounts, history, holds, freezes
├── engine/
│   ├── rule_compiler.py     English rule text -> executable conditions
│   ├── rule_evaluator.py    Condition evaluation, strict typing
│   ├── feature_engine.py    Built-in facts and historical features
│   └── decision_engine.py   The seven-step banking pipeline
├── banking/
│   ├── ledger.py            Balances, reservations, internal transfers
│   ├── hold_manager.py      Hourly analyst capacity and holds
│   ├── analyst.py           Analyst verdict handling
│   └── freeze_manager.py    Account freezes
└── utils/
    ├── datetime_utils.py    BST parsing and clock-hour helpers
    └── response_builder.py  Canonical response shapes
```

### Decision pipeline

Every valid new money event runs these seven steps **in order**:

1. **Money coming in** - `SALARY_CREDIT` and `REMITTANCE_IN` are credited and
   approved; no rules are evaluated.
2. **Frozen account** - outgoing money from a frozen account is declined.
3. **Insufficient funds** - declined when the available balance (balance minus
   reservations) is lower than the requested amount.
4. **Rule engine** - the active ruleset is evaluated.
5. **Hold capacity** - when the hourly analyst capacity is exhausted, `HOLD`
   becomes `APPROVE` with the reason `HOLD_CAPACITY_EXCEEDED`; matched rules
   are preserved.
6. **Freeze** - a `DECLINE` from a rule that requests freezing freezes the
   account.
7. **Ledger effects** - the balance is updated, `balance_after` is computed and
   the original response is stored.

Ledger behaviour: `APPROVE` debits, `HOLD` reserves, `DECLINE` leaves the
balance untouched. A `FRAUD` verdict releases the reservation, a `LEGIT`
verdict captures it. An approved `INTERNAL` transfer credits the receiver.

### Rule language

Rules are plain English. The compiler turns each rule into a condition, an
outcome and a stop flag.

```json
{
  "version": "1",
  "default": {"decision": "APPROVE", "reason": "NONE"},
  "rules": [
    {
      "id": "R_ATO",
      "priority": 10,
      "enabled": true,
      "text": "when failed logins in last 24 hours is greater than or equal to 3 then HOLD with reason ACCOUNT_TAKEOVER and stop"
    }
  ]
}
```

**Condition structures**

- a single fact comparison
- `all: [...]` - every child must match
- `any: [...]` - at least one child must match
- `not: <condition>` - negation

**Operators**

`eq`, `neq`, `gt`, `gte`, `lt`, `lte`, `in`, `not_in`, `contains_any`,
`is_missing`.

**Fraud reasons**

`ACCOUNT_TAKEOVER`, `MULE_ACTIVITY`, `SOCIAL_ENGINEERING_SCAM`,
`CARD_TESTING`, `DORMANT_REACTIVATION`, `NONE`.

**Semantics**

- Missing facts are `null`, never `0` and never `false`.
- Comparisons are strictly typed - a string never satisfies a numeric
  comparison.
- Strings are normalised to Unicode NFC; `contains_any` also lower-cases.
- Disabled rules are skipped.
- Rules run in ascending `priority`, then ascending rule id.
- `stop: true` halts evaluation after a match; `stop: false` continues.
- The default decision applies when no rule matches.

The compiler is deterministic and uses no external LLM. A rule whose condition
cannot be parsed is disabled rather than guessed.

### Event ordering and reliability

`seq` is the authoritative order. `ts` increases with `seq`; `received_at` is
never used for ordering or features.

- **Gap timeout** - 1500 ms.
- **HTTP timeout** - 8 seconds.
- **Out-of-order wave staggering** - up to 100 ms.
- **Concurrent request bursts** - approximately 30 requests.

An event ahead of the expected slot is buffered and its request waits for the
missing predecessor. If the gap is still open after the gap timeout the slot
is abandoned and the buffered events are released.

The same `seq` with the same payload replays the original response exactly;
the same `seq` with a different payload returns `PAYLOAD_MISMATCH`. Events are
never processed twice.

## Running

### Local

```bash
./run.sh            # start on 0.0.0.0:8000
./run.sh test       # run the test suite
```

On Windows PowerShell, start the API with:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python -m uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 1
```

Open `http://localhost:8000/docs` for the interactive API documentation.

### Docker

```bash
docker build -t night-watch:latest .
docker run --rm -p 8000:8000 night-watch:latest
```

**One worker only.** Session state lives in process memory, so multiple
workers would each see a different view of the world.

```bash
uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 1
```

### Public API deployment (Render)

This repository contains a `render.yaml` Blueprint and a Dockerfile that listens
on the port supplied by the hosting platform. To deploy:

1. Push the repository to GitHub (steps below).
2. In Render, choose **New → Blueprint**, connect the GitHub repository, and
   apply the `render.yaml` configuration.
3. Wait for the service to become healthy. Render's dashboard will show its
   public URL; check `<service-url>/health` and open `<service-url>/docs`.
4. Send requests to `<service-url>/decide`.

The Blueprint uses Render's free plan for evaluation. Free services can sleep
when idle, and this application keeps session data only in process memory, so a
restart, sleep, or redeploy clears active sessions. Keep one service instance
and one worker: multiple processes or instances do not share session state.
This project is a simulator; do not send real customer or payment data.

### Netlify

This repository contains a Python FastAPI backend and no frontend. Netlify's
server runtime currently supports Node.js HTTP servers, not Python/ASGI servers;
Netlify Functions are also short-lived serverless handlers and cannot guarantee
the single persistent process this app requires. Deploying this API directly
to Netlify would therefore not work reliably.

If you want a Netlify site, use it for a future static/browser frontend and keep
the API on a long-running Python host such as Render. The frontend can call the
Render API URL; configure CORS on the API for the frontend's exact origin when
that frontend is added. No Netlify configuration is included because there is
currently no frontend to build or publish.

### Temporary public HTTPS tunnel

For short evaluations only, the following scripts expose a locally running
server through an HTTPS tunnel. This is not a production hosting setup.

```bash
./keep_alive.sh start     # server + HTTPS tunnel, under supervision
./keep_alive.sh status    # show what is running
./keep_alive.sh stop      # stop everything
```

The server and the SSH tunnel run under a supervision loop: if either exits,
it is restarted automatically, so the service stays available for the whole
evaluation period. The public URL is printed in the tunnel log
(`/tmp/night-watch-tunnel.log`).

```bash
./deploy.sh tunnel        # simpler variant without supervision
```

### Publishing to GitHub

This folder is already a Git repository on the `main` branch. Review and commit
any intended local changes before pushing. Check `git status --short`, inspect
tracked changes with `git diff`, and open any untracked files before staging so
that secrets or unrelated files are not uploaded. Do not put access tokens in
source files or commit them.

```bash
git status
git diff
git add -A
git commit -m "Prepare Night Watch for deployment"
```

Then create an **empty** GitHub repository (do not initialize it with a README,
license, or `.gitignore`) and connect/push the local branch:

```bash
git remote add origin https://github.com/<your-username>/<repository-name>.git
git push -u origin main
```

If `origin` already exists, use `git remote -v` to inspect it and
`git remote set-url origin https://github.com/<your-username>/<repository-name>.git`
to change it. Authenticate through Git Credential Manager or GitHub's browser
prompt; never paste a personal access token into a command that will be saved
in shell history.

## Tests

```bash
python -m pytest
```

The suite covers the API surface, the rule compiler and evaluator, the feature
engine, the ledger, holds, freezes, analyst verdicts, event ordering,
idempotency, concurrency, and a full Night 0 replay.

`tests/make_fixture.py` regenerates `fixtures/Night_Watch_Night_0.json`, the
recorded regression baseline for the practice night.

## Stack

Python 3.12+, FastAPI, Pydantic, Uvicorn, asyncio, in-memory state, pytest,
Docker.
