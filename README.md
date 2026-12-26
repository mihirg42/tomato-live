# Tomato Live

Food delivery dispatch and live tracking backend for India AI Open Round 2, built with FastAPI, PostgreSQL, Redis and Celery.

**Live demo:** [Swagger UI](https://tomato-live-mihir.up.railway.app/docs)

## Highlights
- **Duplicate orders:** customer-scoped idempotency keys and a PostgreSQL unique constraint make order retries safe; conflicting payloads are rejected.
- **Double assignment and rider overload:** order/rider row locks, unique offer indexes and capacity checks protect concurrent assignment; unpaid orders cannot be accepted.
- **Lost dispatch work:** READY status and a dispatch intent commit together; Celery Beat schedules scans for due work, while 30-second offers expire and retry.
- **Stale rider locations:** Redis GEO searches nearby riders and filters heartbeats 60 seconds or older; authenticated SSE streams status, location and estimated arrival.
- **Forged or repeated payments:** HMAC-SHA256 verifies timestamp and raw webhook bytes; payment event IDs and transactions prevent duplicate processing.
- **Grounded support:** optional Gemini tool calls select tracking or delay intent; the backend reads authorized order facts and renders answers, with a deterministic fallback.

## Load test results

Committed results from the isolated `compose.load.yaml` workload: PostgreSQL 16, Redis 7, four Celery worker processes, 100 simulated riders, 120-second deadline. Riders send location updates, accept offers and deliver promptly so capacity can be reused. No real travel or food-preparation delay.

| Metric | [200 orders](benchmarks/load-200-results.json) | [300 orders](benchmarks/load-300-results.json) |
|---|---:|---:|
| Submission window | 60 s | 90 s |
| Created / accepted / delivered | 200 / 200 / 200 | 300 / 300 / 300 |
| Elapsed | 61.643 s | 91.742 s |
| READY request to accept response P95 | 1.989 s | 2.316 s |
| Confirmed double assignments | 0 | 0 |
| Max sampled assignment / capacity violations | 0 / 0 | 0 / 0 |
| Final active rider slots | 0 | 0 |
| Result | PASS | PASS |

These are synthetic local benchmarks, not measurements of primary deployment capacity. A separate hosted replica retest is documented in [Architecture](ARCHITECTURE.md#verification-and-operational-scope).

## Architecture
```mermaid
flowchart LR
    C[Clients] <-->|HTTP / SSE| A[FastAPI]
    A --> P[(PostgreSQL)]
    A --> R[(Redis GEO / broker)]
    A --> G[Optional Gemini]
    B[Celery Beat] -->|Scan tasks| R
    R --> W[Celery worker]
    W --> P
    W --> R
```

## Quick start

Requires Git, Python 3.12 and Docker Compose; free local ports 8000, 5433 and 6379.

```bash
git clone https://github.com/mihirg42/tomato-live.git
cd tomato-live
python3 - <<'PY'
from pathlib import Path
from secrets import token_hex
values = {key: token_hex(32) for key in ("POSTGRES_PASSWORD", "JWT_SECRET", "PAYMENT_WEBHOOK_SECRET")}
values.update(ENABLE_EVAL_ENDPOINTS="true", CELERY_BROKER_URL="redis://localhost:6379/2")
with open(".env", "x") as env:
    for line in Path(".env.example").read_text().splitlines():
        key = line.split("=", 1)[0]
        env.write(f"{key}={values[key]}\n" if key in values else line + "\n")
Path(".env").chmod(0o600)
PY
docker compose up -d --build
curl --retry 30 --retry-all-errors --retry-delay 2 -fsS http://localhost:8000/ready
```

Open [local Swagger](http://localhost:8000/docs). Alembic runs at API startup. The generated `.env` is local-only; never commit it. Set `LLM_API_KEY` optionally for Gemini; otherwise support uses its fallback.

For test access, call `POST /api/eval/actors` with the example below and authorize with a returned JWT. Enable this hook only in an evaluation or isolated local environment. For a password login, run `docker compose exec api python -m scripts.create_user` and use `POST /api/auth/login`.

```json
{"riders":1,"restaurants":1,"customers":1,"near":{"lat":28.48,"lng":77.18},"rider_capacity":2}
```

## Main API endpoints
| Method | Path | Purpose |
|---|---|---|
| GET | `/health`, `/ready` | Liveness and dependency readiness |
| POST | `/api/auth/login` | Password login, returns JWT |
| GET | `/api/auth/me` | Current identity and role |
| POST | `/api/eval/actors` | Flag-gated actor provisioning and JWTs |
| POST | `/api/orders` | Create order; requires `Idempotency-Key` |
| GET | `/api/orders/{order_id}` | Retrieve authorized order |
| POST | `/api/orders/{order_id}/status` | Authorized status transition |
| POST | `/api/payments/webhook` | Verify signed payment via `X-Signature` |
| POST | `/api/riders/{rider_id}/location` | Update location and heartbeat |
| GET | `/api/riders/{rider_id}/offers` | List pending offers |
| POST | `/api/riders/{rider_id}/offers/{offer_id}/accept` | Accept offer |
| GET | `/api/orders/{order_id}/track` | Customer/admin SSE stream |
| POST | `/api/support/ask` | Customer order support |

## Running tests

With the local Compose stack running, create the dedicated test database and install dependencies on the host. Tests require PostgreSQL on port 5433 and Redis DB 1 on port 6379; they refuse other targets.

```bash
docker compose exec -T db psql -U tomato -d postgres -tAc "SELECT 1 FROM pg_database WHERE datname='tomato_test'" | grep -qx 1 ||
  docker compose exec -T db createdb -U tomato tomato_test
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
(
  set -a; . ./.env; set +a
  TEST_DATABASE_URL="postgresql+psycopg://${POSTGRES_USER}:${POSTGRES_PASSWORD}@localhost:5433/tomato_test" \
  TEST_REDIS_URL="redis://localhost:6379/1" python -m pytest -q
)
```

The suite applies migrations to the test database and exercises HTTP, persistence, concurrency and simulated provider responses. See Architecture for the recorded 151-test run. To reproduce the load benchmarks, use a fresh, disposable `compose.load.yaml` stack with `scripts/load_test.py` (never the live database).

## Known limitations
- SSE polls every two seconds; reconnections read current state rather than replaying missed events. ETA is a distance-based heuristic, not traffic-aware routing.
- Payments simulate a provider; no real payment gateway, refunds or authoritative product pricing.
- Evaluator provisioning is unauthenticated when enabled and uses best-effort cross-store compensation rather than an atomic PostgreSQL/Redis transaction.
- Short synthetic benchmarks do not establish sustained production throughput; the documented Railway deployment has no automatic failover.

[Architecture](ARCHITECTURE.md) · [AI usage disclosure](AI_USAGE.md)
