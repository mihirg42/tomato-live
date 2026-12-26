# Tomato Live — Architecture

## 1. Scope and status

Tomato Live targets a single-city food delivery backend processing 50,000 orders per day. Its critical invariants are one active assignment per order, rider capacity limits, payment-confirmed order acceptance and customer-level access control.

The actor, order, payment, location, asynchronous dispatch, tracking/ETA and grounded support subsystems are implemented. The 151-case local regression suite and two local synthetic load tests passed. An isolated Railway replica also delivered 300 synthetic orders with 100 riders inside the 120-second benchmark. The developer reported a successful public Railway smoke test, including a live Gemini tool call. These results do not establish the 50,000-orders/day target or sustained primary-deployment capacity.

## 2. System design

A modular monolith is chosen to minimize deployment complexity under the competition deadline. The HTTP application contains cohesive modules; separate Celery workers execute asynchronous dispatch and Celery Beat schedules scans.

```mermaid
flowchart TD
    Actor[Customer / Restaurant / Rider] -->|HTTP + JWT| API[FastAPI API]
    Eval[Competition evaluator] -->|Guarded actor provisioning| API
    API -->|Transactions via SQLAlchemy| PG[(PostgreSQL)]
    API -->|Coordinates and heartbeats| RED[(Redis)]
    Pay[Evaluator / simulated payment provider] -->|Signed webhook| API
    API -->|Durable dispatch intent| PG
    Beat[Celery Beat] -->|Periodic scans| Queue[Celery broker on Redis]
    Queue --> Worker[Celery worker]
    Worker -->|Claim intents and persist offers| PG
    Worker -->|Publish dispatch tasks| Queue
    Worker -->|Candidate search| RED
    API -->|SSE tracking| Actor
    API -->|Question and tool schema| LLM[Gemini 3.1 Flash-Lite]
```

The diagram shows implemented paths. Tracking polls PostgreSQL and Redis; it does not currently use Redis Pub/Sub. PostgreSQL is the durable authority for business state. Redis provides rapidly changing operational data, not final assignment truth.

### Modules

| Path | Responsibility |
|---|---|
| `app/api/` | HTTP routes and dependency-based authentication |
| `app/core/` | Settings, JWT/password security, error envelope |
| `app/db/` | Engine, session factory, declarative base, Redis client |
| `app/models/` | Persistent SQLAlchemy mappings and constraints |
| `app/schemas/` | Validated request/response models |
| `app/services/` | Application-level orchestration, actor provisioning, order and payment orchestration |
| `alembic/` | Reproducible schema migrations |
| `tests/` | Initial integration test suite |

The synchronous database approach uses a reusable SQLAlchemy engine with a connection pool, session factory and independently scoped request sessions. Transactions are explicit at write boundaries. Repository abstractions can be introduced if needed, but are not required for the initial design.

## 3. Data ownership

| Storage | Current responsibility | Planned extension |
|---|---|---|
| PostgreSQL | Actor identity, roles, rider capacity, orders, payment events, idempotency, dispatch intents and offers | Additional operational observability |
| Redis | Rider coordinates, heartbeat timestamps, nearby search and Celery broker | Shared tracking subscriptions/Pub/Sub (future) |
| LLM provider | Optional Gemini 3.1 Flash-Lite intent classifier through GenerateContent REST API; no direct database access | Live provider evaluation and observability |

Redis data can be rebuilt from fresh rider updates where appropriate. Losing Redis must not permit double assignment or duplicate payment processing; those decisions will use PostgreSQL transactions and constraints.

## 4. Database schema

Migration `b945bf27176d` defines the actor tables. Migration `f3141fb9142e` adds the order, payment event and dispatch intent tables.

```mermaid
erDiagram
    USERS ||--o| RESTAURANTS : has
    USERS ||--o| RIDERS : has
    USERS ||--o{ ORDERS : places
    RESTAURANTS ||--o{ ORDERS : prepares
    RIDERS o|--o{ ORDERS : assigned
    ORDERS ||--o| PAYMENT_EVENTS : payment
    ORDERS ||--o| DISPATCH_INTENTS : dispatch
    ORDERS {
        uuid id PK
        uuid customer_id FK
        uuid restaurant_id FK
        uuid rider_id FK
        varchar idempotency_key
        varchar status
        numeric total
        float delivery_lat
        float delivery_lng
        timestamptz paid_at
        timestamptz created_at
        timestamptz updated_at
    }
    PAYMENT_EVENTS {
        varchar id PK
        uuid order_id FK, UK
        numeric amount
        timestamptz created_at
    }
    DISPATCH_INTENTS {
        uuid order_id PK, FK
        timestamptz created_at
        timestamptz published_at
    }
    USERS {
        uuid id PK
        varchar name
        varchar email UK
        varchar password_hash "nullable"
        varchar role
        timestamptz created_at
    }
    RESTAURANTS {
        uuid user_id PK, FK
        float latitude
        float longitude
    }
    RIDERS {
        uuid user_id PK, FK
        int capacity
        int active_order_count
    }
```

- Users: roles constrained to customer, restaurant, rider and admin. Emails are unique. IDs use Python-generated UUIDs; creation timestamps default to database time.
- Restaurant: one optional profile per user, with foreign key and latitude/longitude range checks.
- Rider: one optional profile per user, with foreign key and constraints requiring positive capacity and `0 <= active_order_count <= capacity`.
- Evaluator-created users have a nullable password hash and receive JWTs directly. They cannot log in with a password.

Orders have a composite unique constraint on (customer_id, idempotency_key),
positive NUMERIC(12,2) totals, constrained statuses, payment requirements for
accepted and later stages, rider requirements for pickup/delivery and a paired
coordinate range check. Customer role is enforced by the API, not its FK.
The payment event ID is the PK; order_id is also unique, permitting one
successful payment per order. Dispatch intent order_id is both PK and FK.
These constraints protect row state, while legal transitions require service logic.

Shared profile IDs simplify ownership checks. Database FK constraints guarantee that a parent user exists but do not independently enforce that a user's role matches the associated profile; actor provisioning currently maintains that rule in application logic.

## 5. Authentication and authorization

```mermaid
sequenceDiagram
    participant C as Client
    participant A as FastAPI
    participant D as PostgreSQL
    C->>A: POST /api/auth/login
    A->>D: Lookup email
    D-->>A: User and password hash
    A->>A: Verify Argon2 password
    A-->>C: Signed HS256 JWT
    C->>A: GET /api/auth/me + Bearer JWT
    A->>A: Verify signature, issuer, expiration and required claims
    A->>D: Load user by subject UUID
    D-->>A: Current user and role
    A-->>C: Public user attributes
```

JWT claims include subject, issuer, issued-at time and expiration; no role claim is trusted from the client. The current role is obtained from PostgreSQL for authorization. The signing secret is stored in environment configuration, never transmitted in the token. JWT payloads are encoded, not encrypted.

Argon2 protects password storage. Unknown or passwordless users use dummy-hash verification before rejection to reduce account-enumeration timing differences. Missing/invalid credentials return 401; insufficient authorization returns 403 in relevant dependencies. Order retrieval enforces customer, restaurant, assigned rider or admin access. State transitions additionally enforce actor roles. Customer ID for creation is derived from JWT-authenticated identity. Future rider, tracking and AI routes must enforce their own ownership checks.

## 6. Evaluator flow — implemented

```mermaid
sequenceDiagram
    participant E as Evaluator
    participant A as API
    participant P as PostgreSQL
    participant R as Redis
    E->>A: POST /api/eval/actors
    A->>A: Verify feature flag and input
    A->>P: Begin transaction, add users
    A->>P: Flush parent users
    A->>P: Add rider / restaurant profiles
    A->>P: Flush profiles
    A->>R: Pipeline GEOADD + ZADD per rider
    R-->>A: Results
    A->>P: Commit transaction
    A-->>E: Actor IDs, JWTs, capacities
```

Staged flushing explicitly inserts parents before dependent profiles and fixes a foreign key insertion-order bug observed during development. A flush does not commit. If a database insertion fails, the whole transaction rolls back.

Redis initialization occurs after the SQL inserts have been flushed, but before the durable database commit. GEO key `riders:geo` stores longitude and latitude; `riders:last_seen` is a separate timestamp-scored sorted set. Coordinate data and freshness distinguish a nearby rider from an online one. Initial evaluator coordinates are the requested point; subsequent rider location updates use the authenticated rider location endpoint.

The feature flag is false by default. Evaluator actors cannot be administrators, counts are bounded, and the endpoint is intentionally unauthenticated when enabled. For real production this requires stronger access controls or disabling the route. An initialization error rolls back PostgreSQL and triggers best-effort removal of this batch's Redis members. If the SQL commit fails, Redis compensation is also attempted. This is not atomic across both stores: process crashes, uncertain commits or failed compensation can leave inconsistent state. Future dispatch must validate PostgreSQL state and reconcile stale Redis members. Repeated evaluator calls are not deduplicated.

## 7. Order lifecycle, payment and dispatch design

Implemented order state machine:

```mermaid
flowchart LR
    PLACED -->|Unpaid| CANCELLED
    PLACED -->|Payment confirmed| ACCEPTED
    ACCEPTED --> READY
    READY -->|Assigned rider| PICKED_UP
    PICKED_UP --> DELIVERED
```

Cancellation is allowed only for unpaid PLACED orders by an owning customer,
owning restaurant or admin. Restaurant/admin may accept paid orders and mark
them READY. Assigned rider/admin may pick up and deliver; delivery decrements
reserved capacity exactly once. DELIVERED and CANCELLED are terminal.
Assignment is distinct from status and will be implemented on Day 3.

### Order idempotency and transaction ownership

POST /api/orders derives customer_id from the authenticated user and uses
PostgreSQL INSERT ON CONFLICT DO NOTHING RETURNING id against the composite
unique constraint. At default Read Committed isolation, an overlapping
conflicting INSERT waits; the loser reads the committed row, compares the
normalized immutable payload and returns 200 or 409. Different clients may
reuse the same key. The write route commits the request-scoped SQLAlchemy
session (authentication already initiated its transaction).

Status updates use SELECT FOR UPDATE to lock the relevant order. The READY
update and dispatch intent insert commit atomically. Delivery additionally
locks the assigned rider and decrements its active count in the same
transaction. Assignment uses order-then-rider lock ordering.

### Webhook payment processing — implemented

```mermaid
sequenceDiagram
    participant E as Evaluator / Provider
    participant A as Async API route
    participant W as Thread-pool worker
    participant P as PostgreSQL
    E->>A: Signed timestamp + raw JSON bytes
    A->>A: Verify HMAC, freshness, Pydantic schema
    A->>W: Await synchronous payment service
    W->>P: Open transaction; lock order
    W->>P: Validate event ID, amount, order state
    W->>P: Insert event; set paid_at; commit
    W-->>A: Processed or already processed
    A-->>E: HTTP response
```

The digest uses HMAC-SHA256 over timestamp+"."+raw body, with constant-time
comparison and an absolute 300-second timestamp tolerance by default.
The event ID is durable deduplication, while order uniqueness and row locking
prevent multiple successful events for an order. Concurrent payment and
cancellation lock the same order so only one state change wins. Payment event
and paid_at commit atomically. A signed request is manually documented in
OpenAPI because the route reads raw bytes; Pydantic validates after signature
verification. Blocking SQL executes in a thread-pool worker with a separate
session; the async endpoint still awaits completion. A thread pool is not a
durable background worker.

The evaluation webhook secret is environment-supplied. No real gateway,
refunds or payment reconciliation is implemented. A cancelled order can
reject a successful external payment notification; rejecting a notification
does not refund money. The amount is client-supplied for this competition
contract; real commerce requires authoritative pricing.

### Implemented dispatch lifecycle

1. A restaurant marks a paid, accepted order READY.
2. The order transition and durable dispatch intent are written in one PostgreSQL transaction (transactional outbox).
3. A relay publishes the intent to Celery. Recovery scanning handles committed intents that have not been queued.
4. Workers search Redis GEO for nearby riders and reject candidates with no location ping in the previous 60 seconds.
5. Check capacity and existing assignment state against PostgreSQL. Create a persisted, expiring offer.
6. Give the rider 30 seconds to accept. A scheduled check expires unanswered offers and attempts the next candidate rather than holding a worker idle.
7. Acceptance executes in a short PostgreSQL transaction with consistent lock ordering, rechecking offer validity, order assignment and rider capacity.
8. Commit the assignment and capacity update together. Retries, duplicate queue messages and expired/late acceptance are handled idempotently.

Row locks, partial unique offer indexes and explicit transaction ownership enforce the implemented assignment and capacity rules. The rider capacity check constraint alone cannot guarantee multi-row dispatch correctness. Queue delivery is not assumed exactly once; durable recovery, expiry, radius and candidate selection are described in the Day 3 dispatch design below.

### Implemented real-time tracking and support

- **Tracking:** customers may track their own order and administrators may
  track any order. Initial authorization precedes HTTP 200. The async SSE
  generator reads a fresh snapshot every two seconds via a thread pool; each
  read uses a short-lived synchronous SQLAlchemy session and rechecks current
  authorization. Changed snapshots are streamed immediately on the next poll.
  Idle connections receive a heartbeat every 15 seconds; terminal orders,
  disconnects and authorization/DB errors close the stream. Reconnection
  reads current state rather than replaying historical events.
- **Rider location:** a Redis transaction reads GEO coordinates and heartbeat
  together. Missing, stale (60 seconds or older), and unavailable data yield
  explicit state and absent coordinates. PostgreSQL and Redis are not a
  distributed atomic snapshot.
- **ETA:** Haversine distance × 1.3, average speed 20 km/h, rounded up; READY
  orders include rider-to-restaurant plus restaurant-to-delivery travel and
  two minutes for pickup. PICKED_UP uses rider-to-delivery distance.
  DELIVERED returns zero; insufficient coordinates or inactive/cancelled
  orders without an applicable estimate return null. No traffic or routing
  service is used.
- **Delay:** rules use elapsed time since the order's updated_at timestamp and
  known assignment/location state. They report observed conditions, not
  inferred causes such as traffic.
- **Support:** only the owning customer can call the support endpoint. The
  backend checks authorization before calling the configured Gemini 3.1
  Flash-Lite model (`gemini-3.1-flash-lite`), sends only the question
  and function declaration (the question itself might contain personal data),
  validates exactly one get_order_context tool call with an allowlisted
  tracking/delay/both intent, and retrieves fresh authorized facts again.
  It renders the answer from those facts, not from generated prose.
  An unconfigured or failing provider or invalid tool response falls back to
  keyword-based intent selection. Temporary 502/503/504 responses have bounded
  retries with backoff and jitter; timeout settings apply to provider HTTP
  operations, not a strict end-to-end deadline.

Polling duplicates work across concurrent streams. With N active streams,
two-second polling implies approximately N/2 snapshot reads per second,
before initial requests; this is a sizing estimate rather than measured
capacity. Shared subscriptions or Redis Pub/Sub may reduce repeated reads,
but are not implemented. The developer-reported public smoke test verified
SSE snapshot/update delivery and one successful live tool call. Concurrent
stream capacity and sustained deployed load remain unmeasured. The local
151-test suite uses isolated services and simulated provider responses;
changing `LLM_MODEL` does not alter authorization or deterministic rendering.

## 8. Deployment, reliability and scale

Local Docker Compose runs PostgreSQL 16, Redis 7 and an API image with persistent named data volumes. Host ports: PostgreSQL 5433, Redis 6379, API 8000 (loopback only); internal PostgreSQL remains `db:5432`. Local Compose waits for health checks and migrates at API startup; production deployment should run migrations as a controlled release step before scaling API replicas.

### Railway deployment

The competition deployment uses a single Railway project and environment
with five services. API, Worker and Beat use the same repository Dockerfile
with different start commands. Only the API has a public HTTPS domain.

```mermaid
flowchart TD
    Client[Customer / evaluator] -->|HTTPS and SSE| Edge[Railway public edge]
    subgraph Railway[Railway private network]
        API[FastAPI / Uvicorn]
        PG[(PostgreSQL persistent storage)]
        Redis[(Redis persistent storage)]
        Worker[Celery worker - concurrency 2]
        Beat[Celery Beat - one replica]
        API --> PG
        API --> Redis
        Beat -->|dispatch.scan - broker DB 2| Redis
        Redis --> Worker
        Worker --> PG
        Worker --> Redis
    end
    Edge --> API
    API -->|Tool-call classifier| Gemini[Gemini REST API]
```

- API base URL: https://tomato-live-mihir.up.railway.app.
- PostgreSQL and Redis stay on private service references. Redis logical DB 0
  stores rider location/heartbeat state; DB 2 is the queue broker.
- API executes `alembic upgrade head` as its pre-deploy command. Worker and
  Beat must start after initial migration. Settings normalize the hosted
  PostgreSQL URL for Psycopg 3.
- One API instance, one worker service with two worker processes, and one
  Beat scheduler are the initial documented configuration. API and worker
  processes can scale independently; the current deployment is not HA.
- `/health` is process liveness. `/ready` checks PostgreSQL, Redis, broker
  connectivity and a Celery worker ping. It does not prove the Beat scheduler
  is producing work, the queue is draining, or assignment is correct.
- Railway terminates HTTPS and has a finite HTTP request lifetime. A
  15-second SSE heartbeat reduces idle disconnections; clients still need
  to reconnect and receive a fresh snapshot rather than historical replay.
- Keep evaluator provisioning enabled only for the competition environment,
  shared secrets in service variables, and the services awake throughout
  the evaluation window.

### Verification and operational scope

- 151 tests passed in 3.62s in an independent local regression run of
  commit `a9f8fcc1f5a743fa411b2eab7eef87a7794167dc`, using guarded test
  PostgreSQL and Redis.
- The committed isolated Compose benchmarks delivered 200 orders in 61.643s
  and 300 orders in 91.742s with 100 riders, zero confirmed double assignments
  and zero sampled/final capacity violations. P95 READY-to-accept response
  latency was 1.989s and 2.316s respectively. The workload is synthetic.
- An authorized, isolated Railway replica retest on 26 December 2026
  delivered 300 orders with 100 simulated riders in 104.782s (120s deadline),
  with P95 READY-to-accept response latency of 17.227s, zero confirmed double
  assignments, zero sampled assignment/capacity violations and no recorded
  request/workload errors. Across 102 audit samples, peak observed database
  connections were 14, lock waits 1, due intents 7 and default-queue waiting
  messages 2. The replica used separate storage and colocated Singapore
  services; it was deleted after testing. An earlier cross-region trial
  failed the deadline. See the README's hosted benchmark table for details.
  This is synthetic evidence from a temporary replica, not a benchmark of
  the primary evaluation deployment or a sustained-throughput guarantee.
- A developer-reported public smoke test completed a single order with
  successful dispatch, live Gemini tool use and SSE updates. Earlier
  transient timeouts and unmatched-offer failures were observed.
- Controlled restart/reconnection evidence and sustained deployed capacity
  remain separate checks. Monitor queue backlog, request errors, DB
  connections, resource usage and uptime. The organizer's load test and
  availability through 31 January 2027 are not yet established.

## 9. Known limitations and trade-offs

- Current actor provisioning crosses PostgreSQL and Redis without a distributed transaction; rollback and best-effort Redis compensation handle ordinary failures, but crash recovery and reconciliation are still needed.
- JWTs expire after a configured interval; no token revocation list or refresh flow is implemented.
- Current auth uses database lookup each request for fresh user roles rather than caching role claims.
- Public deployment is single-instance and does not provide automatic failover; neither local load results nor a short-lived hosted replica benchmark guarantee primary-deployment capacity.
- Tests require an explicit isolated PostgreSQL database and Redis logical database, and remove only their own generated actor rows and Redis members during teardown.
- Evaluator actor creation is unauthenticated when enabled by design. A real production environment needs additional abuse controls or a disabled evaluator route, plus stronger operational monitoring and scaling as required.

### Day 3 dispatch design

READY transaction persists a dispatch intent. Celery Beat emits a scan every second; a worker claims due intents using short publication leases and SKIP LOCKED, then enqueues one dispatch task per order. A lost publish is retried after lease expiry; a lost task or failed transaction remains due. A duplicate job locks its order and checks current assignment, offer status and next_attempt_at before doing work. Published_at is now the most recent publication lease timestamp, not proof of broker delivery.

Redis GEOSEARCH finds candidates within 5 km of the restaurant; heartbeat sorted-set scores exclude riders whose most recent ping is 60 seconds old or older. PostgreSQL confirms rider existence and capacity. Pending unexpired offers reserve slots; one pending and one accepted offer per order are separately enforced by partial unique indexes. Offer creation and assignment lock order then rider; acceptance refreshes the locked rider row, checks expiry/freshness and updates order, offer and count atomically. Delivery releases capacity in the existing order service. Expiry uses a stored deadline, never a sleeping worker; new candidates are preferred, then previously offered riders in least-recently-offered order. If no eligible candidate, retry after three seconds. No hard real-time guarantee; clock sync, Redis availability, DB latency and queue backlog matter. Redis freshness and coordinates are advisory, not transactionally coupled to PostgreSQL. Stale entries filtered; periodic cleanup is future work. Local synthetic load, isolated hosted replica and public smoke evidence are recorded above; sustained production load and failure recovery remain separate validation concerns.
