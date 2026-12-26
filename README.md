# Tomato Live

Tomato Live is a backend for order dispatch and live delivery tracking, developed for the India AI Open Round 2 competition. The design targets a city handling 50,000 orders per day, with safe concurrent rider assignment, live tracking, and grounded AI customer support.

**Current status (26 December 2026):** Authentication, orders, signed payment webhooks, durable Celery dispatch, rider offers, live SSE tracking, heuristic ETA and grounded AI support are implemented. The Railway competition deployment has completed a developer-reported public end-to-end smoke test including a live Gemini tool call. Local regression, synthetic Compose benchmarks and a successful isolated Railway replica benchmark are documented below; sustained production throughput and high availability are not established.

- **Live API:** https://tomato-live-mihir.up.railway.app
- **Swagger:** https://tomato-live-mihir.up.railway.app/docs
- **Health:** https://tomato-live-mihir.up.railway.app/health
- **Readiness:** https://tomato-live-mihir.up.railway.app/ready

See [ARCHITECTURE.md](ARCHITECTURE.md) for design and limitations and [AI_USAGE.md](AI_USAGE.md) for AI assistance and verification history.

## Technology stack

| Component | Technology |
|---|---|
| API | Python 3.12 (container), FastAPI, Uvicorn |
| Validation and configuration | Pydantic, Pydantic Settings |
| Durable data | PostgreSQL 16, SQLAlchemy, Psycopg, Alembic |
| Location and heartbeat storage | Redis 7, redis-py |
| Authentication | PyJWT (HS256), Argon2 via pwdlib |
| Testing | pytest, FastAPI TestClient (HTTPX) |
| Development and packaging | Docker Compose, Git |
| Asynchronous dispatch | Celery workers and Beat, Redis broker |
| Live tracking | Server-Sent Events (SSE) |
| AI support | Gemini 3.1 Flash-Lite via Google GenerateContent REST API, HTTPX, deterministic fallback |

## Quick start

### Prerequisites

- Git, Python 3.12 recommended, Docker Desktop/Engine with Docker Compose.
- Available host ports: 8000 (API), 5433 (PostgreSQL), 6379 (Redis).
- The development PostgreSQL port is **5433** to avoid conflict with an existing local PostgreSQL service on 5432.

```bash
git clone https://github.com/mihirg42/tomato-live.git
cd tomato-live
cp .env.example .env
python3 -c "import secrets; print(secrets.token_hex(32))"
```

Set the generated value as `JWT_SECRET` in `.env`. Do not commit the file or its contents.

### Option A: Run the entire stack with Docker

```bash
docker compose up -d --build
docker compose ps
docker compose logs api
```

The API starts after PostgreSQL and Redis report healthy, applies Alembic migrations, and listens on port 8000. The Compose API uses internal hostnames `db:5432` and `redis:6379`, overriding the local connection URLs.

### Option B: Run the API in a local virtual environment

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
docker compose up -d db redis
alembic upgrade head
python -m uvicorn app.main:app --reload
```

If the containerized API is already running, stop it first with `docker compose stop api` to avoid a port 8000 conflict.

Verify:

```bash
curl http://localhost:8000/health
curl http://localhost:8000/ready
```

Interactive API: http://localhost:8000/docs

OpenAPI schema: http://localhost:8000/openapi.json

## Configuration

The repository includes `.env.example`. Copy it to `.env` and supply local or hosting-provider values as appropriate.

| Variable | Purpose | Local example/default |
|---|---|---|
| `POSTGRES_USER` | PostgreSQL account (Compose) | `tomato` |
| `POSTGRES_PASSWORD` | PostgreSQL password (Compose) | Local-development placeholder; replace when deployed |
| `POSTGRES_DB` | Database name | `tomato` |
| `DATABASE_URL` | SQLAlchemy/PostgreSQL connection URL | `postgresql+psycopg://tomato:<password>@localhost:5433/tomato` |
| `REDIS_URL` | Redis connection URL | `redis://localhost:6379/0` |
| `JWT_SECRET` | Required HS256 signing secret (minimum 32 characters) | Generate a random secret |
| `JWT_EXPIRE_MINUTES` | Access token lifetime | `120` |
| `ENABLE_EVAL_ENDPOINTS` | Enable evaluator user provisioning | `false` |
| `PAYMENT_WEBHOOK_SECRET` | HMAC signing secret shared with the evaluator/payment provider | Set through environment; never commit |
| `PAYMENT_TIMESTAMP_TOLERANCE_SECONDS` | Maximum absolute timestamp difference | `300` |
| `LLM_API_KEY` | Optional Google API key; keep server-side | Unset uses fallback |
| `LLM_MODEL` | Tool-call classifier | `gemini-3.1-flash-lite` |
| `LLM_TIMEOUT_SECONDS` | HTTPX timeout setting for provider requests | `15` |

The local database password and URL must match. Keep secrets in environment variables or the deployment platform's secret store. The sample database password is for local use only.

## Docker and migrations

```bash
docker compose ps                   # Service status
docker compose logs -f api          # API logs
docker compose exec db psql -U tomato -d tomato -c '\dt'
docker compose exec redis redis-cli ping
docker compose down                 # Stop and remove containers; retain named volumes
```

PostgreSQL and Redis data use named volumes. Do not use `docker compose down -v` unless deliberately deleting the local data.

Local migrations (with the Python environment activated):

```bash
alembic current
alembic upgrade head
alembic check
```

Initial migration `b945bf27176d` creates users, restaurants and riders. Revision `f3141fb9142e` adds orders, payment_events and dispatch_intents.

## API usage

| Method | Endpoint | Authorization |
|---|---|---|
| GET | `/health` | Public; API liveness |
| GET | `/ready` | Public; PostgreSQL, Redis, broker and worker response |
| POST | `/api/auth/login` | Email and password |
| GET | `/api/auth/me` | Valid JWT bearer token |
| POST | `/api/eval/actors` | Available only if evaluation is explicitly enabled |
| POST | `/api/orders` | Customer JWT and Idempotency-Key header |
| GET | `/api/orders/{order_id}` | Owning customer, owning restaurant, assigned rider or admin |
| POST | `/api/orders/{order_id}/status` | Authorized actor for requested transition |
| POST | `/api/payments/webhook` | HMAC-signed raw body and X-Signature header |
| POST | `/api/riders/{rider_id}/location` | Owning rider or admin |
| GET | `/api/riders/{rider_id}/offers` | Owning rider or admin |
| POST | `/api/riders/{rider_id}/offers/{offer_id}/accept` | Owning rider or admin |
| GET | `/api/orders/{order_id}/track` | Owning customer or admin; SSE |
| POST | `/api/support/ask` | Owning customer |
| GET | `/docs` | Interactive documentation |

Errors use a consistent JSON envelope, for example:

```json
{
  "error": {
    "code": "HTTP_401",
    "message": "Invalid or missing authentication credentials"
  }
}
```

### Create a local test login

There are no committed shared passwords. Use the interactive provisioning script from the project root with the local virtual environment active:

```bash
python -m scripts.create_user
```

Enter a name, email, role (`customer`, `restaurant`, `rider`, or `admin`) and a password of at least 12 characters. The script stores a password hash and creates a profile when applicable. Use this script only with an authorized development database.

### Log in and view the current user

In Swagger UI, submit `POST /api/auth/login` with the credentials you created.

```json
{
  "email": "customer@example.com",
  "password": "<your-test-password>"
}
```

The returned `access_token` is used in the Authorization header:

```bash
curl http://localhost:8000/api/auth/me \
  -H "Authorization: Bearer <access_token>"
```

Do not expose tokens, passwords or signing secrets in public logs or screenshots.

### Evaluator actor endpoint

Set `ENABLE_EVAL_ENDPOINTS=true` in your local configuration (restart/recreate the API to apply the change). This endpoint is intentionally available for competition evaluation, but should remain disabled in an ordinary production environment.

```bash
curl -X POST http://localhost:8000/api/eval/actors \
  -H "Content-Type: application/json" \
  -d '{
    "riders": 2,
    "restaurants": 1,
    "customers": 1,
    "near": {"lat": 28.4089, "lng": 77.3178},
    "rider_capacity": 2
  }'
```

The response contains three lists of actors, with their IDs and signed JWTs; rider records also include capacity. Evaluator-created users do not have passwords. Rider locations and last-seen timestamps are initialized in Redis, and restaurant coordinates are persisted in PostgreSQL. Each call creates new actors; it is not an idempotent operation. An ordinary Redis initialization failure rolls back actor creation in PostgreSQL; Redis entries are removed on a best-effort basis. There is no distributed transaction.

### Orders and lifecycle

Create an order with a customer JWT and a unique client-generated key:

```bash
curl -X POST http://localhost:8000/api/orders \
  -H "Authorization: Bearer <customer_token>" \
  -H "Idempotency-Key: <new_unique_key>" \
  -H "Content-Type: application/json" \
  -d '{"restaurant_id":"<restaurant_uuid>","total":500,"delivery_lat":28.4089,"delivery_lng":77.3178}'
```

The response includes id, status, total, customer_id, restaurant_id,
rider_id, delivery coordinates, paid_at and timestamps. New orders start
PLACED with a null paid_at. The two delivery coordinates are optional but
must be present together. Total is a positive decimal with at most two
fractional digits, consistently measured in the same monetary units as
the webhook amount. This is a proposed request schema because the brief
does not define menu items, pricing or a full order creation payload.
A production system should compute prices server-side.

Use a distinct key for each new logical order. Retrying the same customer,
key and normalized payload returns the existing order's current representation
(200, rather than the original 201). Reusing the key with different data
returns 409. The unique constraint is scoped by customer so different
customers can independently use the same key.

Retrieve with GET /api/orders/{order_id}. To change status, send
`{"status":"ACCEPTED"}` (or another legal target) to
POST /api/orders/{order_id}/status as the appropriate authorized actor:

| Transition | Authority | Guard |
|---|---|---|
| PLACED → ACCEPTED | Owning restaurant or admin | Paid |
| PLACED → CANCELLED | Owning customer, restaurant or admin | Unpaid |
| ACCEPTED → READY | Owning restaurant or admin | Durable dispatch intent written atomically |
| READY → PICKED_UP | Assigned rider or admin | Assigned rider exists |
| PICKED_UP → DELIVERED | Assigned rider or admin | Release one reserved capacity unit |

All other transitions are rejected with 409; insufficient permissions return
403. DELIVERED and CANCELLED are terminal. Paid cancellation/refunds are
outside this implementation. Assignment itself is a Day 3 task.

### Payment webhook

POST /api/payments/webhook accepts a JSON event such as:

```json
{"id":"<unique_payment_event_id>","type":"payment.succeeded","data":{"order_id":"<order_uuid>","amount":500}}
```

The required header has form `X-Signature: t=<unix_seconds>,v1=<hex_digest>`.
The digest is HMAC-SHA256 over the ASCII timestamp, a literal dot and the
original body bytes, keyed by PAYMENT_WEBHOOK_SECRET. Use the competition
provided secret via deployment configuration only. The proposed timestamp
tolerance is 300 seconds; both stale and excessively future events are rejected.

A valid first event returns `{"status":"processed","order_id":"..."}`;
an identical legitimate retry inside the allowed window returns
`{"status":"already_processed","order_id":"..."}`. Event ID reuse for
different data, mismatched amount, cancelled order or a new event for an
already paid order returns 409. Unrecognized order returns 404, invalid
signature/timestamp 401 and missing configuration 503. Payment recording and
paid_at are atomic in PostgreSQL.

Local simulation only (set PAYMENT_WEBHOOK_SECRET in the untracked .env,
restart the API after configuration changes):

```bash
python -m scripts.generate_signature  # sign exact one-line JSON for Swagger
python -m scripts.send_payment        # sends an event and identical retry
```

The competition evaluator can send the signed events; normal production
requires a real provider integration, refunds and reconciliation. These
scripts do not collect money.

## Testing

The integration suite uses real PostgreSQL and Redis services. The support contract tests simulate the provider and storage; Day 4 integration tests also exercise real test-owned database and Redis records. Use the dedicated local
`tomato_test` database on port 5433 and Redis logical DB 1. Do not use an
operational database.

```bash
source .venv/bin/activate
python -m pip install -r requirements.txt
docker compose up -d db redis
docker compose exec db createdb -U tomato tomato_test  # first run only
```

Using the local example credentials (adjust the username and password if changed):

```bash
export TEST_DATABASE_URL=postgresql+psycopg://tomato:local-development-only@localhost:5433/tomato_test
export TEST_REDIS_URL=redis://localhost:6379/1
python -m pytest -v
unset TEST_DATABASE_URL TEST_REDIS_URL
```

The test configuration refuses to start unless both explicit local test URLs are
valid. It overrides application settings before the database engine or Redis
client is imported, generates a temporary JWT signing secret, enables evaluator
endpoints for the test process, and applies migrations to the test database.
Tests delete only the rows and Redis members they create; they do not truncate
tables or flush the entire Redis database. Run the suite serially.

Coverage includes liveness/readiness, password hashing, valid and invalid login,
expired/tampered JWTs, role and ownership checks, current database roles,
evaluator provisioning, malformed input, feature gating and Redis failure
rollback/compensation, order ownership and state transitions, duplicate keys,
signed webhook validation, payment amount and replay checks, and concurrent
payment/cancellation and READY transitions. Additional races verify different
payment events for one order and event ID reuse across orders.

The Day 2 follow-up suite was run on a staged copy of the repository with
real isolated local PostgreSQL and Redis: **56 passed, 1 warning in 2.49s**
(26 Day 1 cases and 30 Day 2 cases). The warning is Starlette's HTTPX
TestClient deprecation warning. Run the suite again on the committed version.
That historical suite did not establish load or deployment behavior.
The later 151-test suite was independently rerun on commit
`a9f8fcc1f5a743fa411b2eab7eef87a7794167dc`: **151 passed in 3.62s**
using isolated local PostgreSQL and Redis.

## Feature status

| Requirement | Current state |
|---|---|
| M1 Authentication, authorization, validation | JWT login, current-user endpoint, role/ownership checks and common error handling implemented and locally tested |
| Evaluator actor hook | Implemented with guarded provisioning and initial Redis location/heartbeat data |
| M2 Order lifecycle and idempotency | Implemented and tested locally; public smoke test completed order creation through delivery |
| M3 Rider location ingestion and nearby search | Implemented with Redis GEO and server heartbeat freshness |
| M4 Asynchronous dispatch and concurrency | Durable intents, Celery worker/Beat, expiring offers and atomic capacity-safe assignment implemented |
| M5 Live tracking and ETA | Authenticated SSE snapshots/updates, location freshness and heuristic ETA implemented; public snapshot/update test passed |
| M6 Signed payment webhook | Implemented and tested locally, including signature, timestamp, amount, deduplication and races |
| M7 Grounded AI support | Customer-owned order access, tracking/delay/both intents and grounded fallback; public smoke test reported source=llm_tool |
| Engineering quality | 151 regression tests passed; committed 200/300-order local benchmarks passed; isolated Railway replica delivered 300 orders in 104.782s; public single-order smoke test passed (reported) |

## Deployment

The local Compose configuration is for development. A competition deployment needs a reachable HTTPS web service, durable PostgreSQL, Redis compatible with the chosen GEO/queue features, a background worker and SSE support. Inject deployment secrets through the hosting environment; run schema migrations during release. Keep the evaluator feature flag enabled only on the competition evaluation environment.

The competition API is hosted at https://tomato-live-mihir.up.railway.app.
Use the live URLs above and the Railway configuration below. Only the API
requires a public domain. The deployment is intended to remain accessible
through 31 January 2027; future availability must be monitored, not assumed.

### Day 3 — rider locations and dispatch

`POST /api/riders/{id}/location` (rider's bearer token): JSON `{"lat":28.4089,"lng":77.3178}`. Send every five seconds; no client timestamp. `GET /api/riders/{id}/offers` returns active `{"offers":[{"offer_id":"...","order_id":"..."}]}`.
`POST /api/riders/{id}/offers/{offer_id}/accept`: no request body; returns the assigned order (still READY). Repeating an accepted offer returns the order without increasing capacity. Expired/unavailable offers return 409. Only the owning rider or admin may access these routes.

Start local API, worker and one beat process in separate activated terminals:

```sh
python -m pip install -r requirements.txt
alembic upgrade head
python -m uvicorn app.main:app --reload
celery -A app.celery_app:celery_app worker --loglevel=INFO --pool=solo
celery -A app.celery_app:celery_app beat --loglevel=INFO
```

Or rebuild Compose: `docker compose up -d --build`. Keep only one beat instance; workers can scale independently. Local Redis DB 0 stores coordinates; DB 2 is the Celery broker. `DISPATCH_RADIUS_KM=5`, heartbeat timeout 60s and offers last 30s. Send regular location pings during manual testing. Run integration tests without a live worker against the guarded test PostgreSQL database and Redis DB 1. Do not point worker/beat at the test database while tests run.


### Day 4 — live tracking and grounded support

Tracking uses an authenticated GET and streams `text/event-stream`. The owning
customer and admins can track an order. Other users are rejected before opening
the stream. Supply a valid order ID and bearer token:

```bash
curl -N -H "Authorization: Bearer $CUSTOMER_TOKEN" \
  "http://localhost:8000/api/orders/$ORDER_ID/track"
```

The stream sends `retry: 2000`, an initial `snapshot`, changed `update` events,
and idle heartbeat comments (15 seconds). A new connection reads current state.
The server polls every two seconds, rechecks authorization, and closes on
terminal status, disconnect or a `tracking_error`. Missing/stale/unavailable
rider location is explicit and never replaced with fabricated coordinates.

Customer support is a synchronous POST authorized only for the owning customer:

```bash
curl -X POST "http://localhost:8000/api/support/ask" \
  -H "Authorization: Bearer $CUSTOMER_TOKEN" \
  -H "Content-Type: application/json" \
  -d "{\"order_id\":\"$ORDER_ID\",\"question\":\"Where is my order and why is it late?\"}"
```

The configured model, Gemini 3.1 Flash-Lite (`gemini-3.1-flash-lite`),
classifies the text as tracking, delay or both with a single validated
function call. The model can be selected through `LLM_MODEL`. The backend retrieves current facts itself and renders the
answer. `source` is `llm_tool` for an accepted provider response or `fallback`
when the provider is missing, unavailable or returns an invalid response.
No actual order context is sent to the model, but the customer's submitted
question is sent to Google and may itself contain personal data. Avoid sending
unnecessary personal information in prompts.

Run the Day 4 suite with the isolated test URLs above:

```bash
python -m pytest -v tests/test_day4.py tests/test_support.py
python -m pytest -v
```

Day 4.5 staged verification: 151 passing tests, including 43 new Day 4 tests
and 40 support contract tests. New coverage includes ETA, delay classification,
fresh/stale/missing Redis data, SSE authentication/updates/heartbeat/error
closure, role revalidation, and real-storage support with a simulated provider.
The active-stream tests drive the async generator directly; they do not measure
real proxy throughput. Tests never require a live Google API key.

Optional live provider check (uses the configured API key and consumes quota):

```bash
python -c 'from app.services.support import request_tool_call; print(request_tool_call("Where is my order?")); print(request_tool_call("Why is my order late?")); print(request_tool_call("Where is my order and why is it late?"))'
```

Expected classifications are `tracking`, `delay`, and `both`. Provider
availability and classification accuracy are not established by the mock
tests. The ETA is a heuristic, not a routing-service guarantee; polling cost
scales with active connections. The public smoke test verifies a single
stream and live tool call; concurrent SSE capacity remains unmeasured.

### Railway competition deployment

Use a single Railway project and environment containing PostgreSQL, Redis,
and three services built from this repository's Dockerfile. Keep PostgreSQL,
Redis, Worker and Beat private; generate a public HTTPS domain only for API.
Attach persistent storage to the database services. Do not enable sleeping
or scale Beat beyond one replica.

Configure these variables on API, Worker and Beat (service names are example
names; match your Railway project):

```dotenv
DATABASE_URL=${{Postgres.DATABASE_URL}}
REDIS_URL=${{Redis.REDIS_URL}}
CELERY_BROKER_URL=redis://${{Redis.REDISUSER}}:${{Redis.REDISPASSWORD}}@${{Redis.REDISHOST}}:${{Redis.REDISPORT}}/2
JWT_SECRET=<shared secret>
PAYMENT_WEBHOOK_SECRET=<shared competition signing secret>
ENABLE_EVAL_ENDPOINTS=true
```

The PostgreSQL URL is normalized to the psycopg driver by application settings.
Set API-only `PORT=8000`, `LLM_API_KEY` and `LLM_MODEL=gemini-3.1-flash-lite`.
Use real secrets in Railway variables, never in this file or Git. The evaluator
endpoint provisions actors without login; enable it only on the dedicated
competition environment.

| Service | Start command | Pre-deploy command | Health path |
| --- | --- | --- | --- |
| API | python -m uvicorn app.main:app --host 0.0.0.0 --port 8000 | alembic upgrade head | /health |
| Worker | celery -A app.celery_app:celery_app worker --loglevel=INFO --concurrency=2 | none | none |
| Beat | celery -A app.celery_app:celery_app beat --loglevel=INFO --schedule=/tmp/celerybeat-schedule --pidfile=/tmp/celerybeat.pid | none | none |

Deploy API first so migrations finish before starting Worker and Beat. Check
`/ready` only after the worker is running. Keep one replica of each service
initially; stop the previous Beat before starting a replacement to avoid
overlapping schedulers. This is a single-instance deployment, not HA.

To run a single synthetic order through the public endpoints from a local
activated virtual environment:

```bash
python -m scripts.smoke_deployment https://tomato-live-mihir.up.railway.app
```

Enter the competition payment signing secret privately when prompted. The
script creates new actors and a synthetic order; it leaves those records in
the competition database and never connects to storage directly. Run before
sharing the service with evaluators, not against real orders. Check that the
script reports live LLM use as well as delivery and public SSE updates.
Never run the isolated Compose load simulator against this deployment.
Public SSE clients need to reconnect after platform connection limits;
reconnecting reads a new snapshot.

### Test login and evaluator instructions

Use the competition evaluator endpoint `POST /api/eval/actors` with
`ENABLE_EVAL_ENDPOINTS=true` to create customers, restaurants and riders
and obtain fresh access tokens without shared passwords. This endpoint is
intentionally enabled only for the competition environment.

For manual evaluation with Swagger, use these intentionally public, dedicated
competition-only accounts:

| Role | Email | Demo password |
|---|---|---|
| Customer | `evaluation.customer@example.com` | `TomatoDemo-Customer-2026!` |
| Restaurant | `evaluation.restaurant@example.com` | `TomatoDemo-Restaurant-2026!` |
| Rider | `evaluation.rider@example.com` | `TomatoDemo-Rider-2026!` |

These shared accounts are non-admin and only for disposable synthetic test data.
Do not reuse their passwords elsewhere, enter real customer data, or use them
for automated load tests. For isolated test actors, use the evaluator hook above.
Never commit real credentials, database credentials or signing secrets.

Open the [live Swagger UI](https://tomato-live-mihir.up.railway.app/docs).
Use `POST /api/auth/login` with the email and demo password for the role, copy
the returned access token into Swagger's **Authorize** dialog, then call
`GET /api/auth/me` to confirm the actor ID and role. Repeat login and
authorization to switch roles. Riders must send a location heartbeat before
receiving dispatch offers.

### Day 5 — reproducible local load testing

Use the dedicated `compose.load.yaml` only. It provisions a fresh
`tomato_load` database and Redis instance in a separate Compose project.
The simulator refuses non-load environments and requires a fresh database
by default. Its scripts are mounted read-only into the API container.

```bash
docker compose -p tomato-load -f compose.load.yaml up -d --build
# Repeat this check until it returns ready:
docker compose -p tomato-load -f compose.load.yaml exec -T api python -c 'import urllib.request; print(urllib.request.urlopen("http://127.0.0.1:8000/ready", timeout=5).read().decode())'
docker compose -p tomato-load -f compose.load.yaml exec -T api python -m scripts.load_test --orders 200 --riders 100 --submit-window 60 --deadline 120
```

Ensure API readiness before starting. Between runs delete only the disposable
load project's volumes, then rebuild and verify readiness:

```bash
docker compose -p tomato-load -f compose.load.yaml down -v
docker compose -p tomato-load -f compose.load.yaml up -d --build
# Repeat the readiness check above before starting.
docker compose -p tomato-load -f compose.load.yaml exec -T api python -m scripts.load_test --orders 300 --riders 100 --submit-window 90 --deadline 120
docker compose -p tomato-load -f compose.load.yaml down -v
```

**Warning:** `down -v` permanently removes the named volumes of the selected
Compose project. The above commands intentionally target only `tomato-load`;
never use them against your development or live database.

Committed benchmark evidence (100 simulated riders in each run; 120-second
deadline):

| Metric | 200 orders | 300 orders |
| --- | ---: | ---: |
| Orders created / accepted / delivered | 200 / 200 / 200 | 300 / 300 / 300 |
| Submission window (s) | 60 | 90 |
| Total elapsed (s) | 61.643 | 91.742 |
| READY request to accept response P50 (s) | 1.206 | 1.311 |
| READY request to accept response P95 (s) | 1.989 | 2.316 |
| READY request to accept response max (s) | 2.189 | 5.172 |
| Confirmed double assignments | 0 | 0 |
| Maximum sampled assignment violations | 0 | 0 |
| Maximum sampled capacity violations | 0 | 0 |
| Final active slots | 0 | 0 |
| Result | PASS | PASS |

Raw JSON: [200 orders](benchmarks/load-200-results.json) and
[300 orders](benchmarks/load-300-results.json). These are local synthetic
workloads with prompt simulated rider movement and delivery. They do not
certify Railway capacity, real-world delivery times or 50,000 orders/day.

### Hosted load-test evidence — isolated Railway replica

On 26 December 2026, an authorized synthetic load retest ran against a
temporary, production-comparable Railway replica in Singapore
(`load-retest-d6c6b2`). The replica used separate PostgreSQL and Redis
storage and evaluation credentials. API, Worker, Beat, PostgreSQL and
Redis were colocated in the Singapore region. This was **not a load test
of the primary competition deployment**. The temporary replica was removed
after the run.

| Metric | Railway replica |
| --- | ---: |
| Requested orders / simulated riders | 300 / 100 |
| Deadline (s) | 120 |
| Orders created / accepted / delivered | 300 / 300 / 300 |
| Total elapsed (s) | 104.782 |
| READY request to accept response P50 (s) | 5.988 |
| READY request to accept response P95 (s) | 17.227 |
| READY request to accept response max (s) | 24.420 |
| Confirmed double assignments | 0 |
| Database audit samples | 102 |
| Maximum sampled assignment violations | 0 |
| Maximum sampled capacity violations | 0 |
| Maximum observed PostgreSQL connections | 14 |
| Maximum observed PostgreSQL lock waits | 1 |
| Maximum observed due dispatch intents | 7 |
| Maximum observed default-queue waiting messages | 2 |
| Successful HTTP responses (including 300 order creations) | 5,247 |
| Recorded request/workload errors | 0 |
| Final active rider slots | 0 |
| Final due intents / default-queue waiting messages | 0 / 0 |
| Result | PASS |

The run completed the 300-order/100-rider workload within the 120-second
benchmark and found no assignment or capacity violations in the recorded
audits. The earlier hosted trial had failed to finish within the deadline
with services in different regions; the colocated retest subsequently passed.
This comparison does not isolate region placement as the sole cause.

The queue observation covers waiting messages on the default Redis-backed
Celery queue; it excludes reserved/running tasks. The results above summarize
the recorded retest rather than representing a new raw JSON benchmark file.
They are evidence of the measured synthetic workload on the temporary
replica, not a guarantee of primary deployment performance, sustained
50,000-orders/day throughput, actual delivery travel times or high availability.

### Public deployment evidence and remaining checks

On 26 December 2026 the developer reported a successful end-to-end public
smoke test: readiness, actor provisioning, order retry, signed payment
deduplication, rider offer/assignment, live Gemini support (`source=llm_tool`),
SSE snapshot and updates, and final delivery. Total wall time was 60.99 seconds
(including interactive secret entry and network waits), not a dispatch latency
measurement. Earlier runs timed out or received no matching rider offer.
Changing the test coordinates was followed by a successful run; interference
from earlier unfinished synthetic orders is plausible but was not confirmed.
Run the smoke test only against the authorized evaluation environment.

Manual login verification, controlled API/worker restart and SSE reconnection
checks are separate acceptance items; confirm their results before marking
them complete. Review and remove only known synthetic test data if necessary
before opening the deployment to evaluators. Do not erase the live database
or expose database ports or credentials. Monitor Railway usage and uptime
through the evaluation window.
