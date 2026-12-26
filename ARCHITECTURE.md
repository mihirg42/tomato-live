# Tomato Live — Architecture

## 1. Scope and invariants

Tomato Live is a single-city food delivery backend for India AI Open Round 2. It implements authenticated order management, signed payment events, asynchronous rider dispatch, live tracking and grounded customer support. The 50,000-orders/day requirement is a design target, not a demonstrated capacity.

The API and background-worker write paths must preserve these invariants:

- One order has at most one assigned rider and at most one accepted offer; repeating an acceptance cannot consume capacity twice.
- A rider's active order count matches assigned READY and PICKED_UP orders; active assignments plus unexpired pending offers never exceed capacity.
- One customer-scoped idempotency key identifies one order; one order has at most one successful payment event.
- Orders advance only through legal transitions; acceptance requires payment, pickup/delivery require assignment, and cancellation requires an unpaid PLACED order.
- Only authorized roles and owners may read or change order data; support never fabricates an order status, location or ETA.

PostgreSQL constraints enforce row-level facts. Cross-row invariants, transition authorization and consistency between assignments and counters also depend on the transactional service logic; arbitrary direct SQL writes are not safe.

## 2. Components

```mermaid
flowchart LR
    C[Customer / restaurant / rider] <-->|JWT HTTP / SSE| A[FastAPI]
    E[Evaluator] -->|Actor provisioning| A
    P[Payment simulator] -->|Signed webhook| A
    A -->|Orders, actors, payment, intents| DB[(PostgreSQL)]
    A -->|Location / heartbeat| R[(Redis DB 0)]
    B[Celery Beat] -->|dispatch.scan every second| Q[(Redis broker DB 2)]
    Q --> W[Celery worker]
    W -->|dispatch.one| Q
    W -->|Claim intents, lock orders/riders, persist offers| DB
    W -->|Nearby rider search| R
    A -->|Optional question + tool schema| G[Gemini]
```

- A modular FastAPI application exposes routes in `app/api/`; domain operations are in `app/services/`, SQLAlchemy models in `app/models/` and schema migrations in `alembic/`.
- `compose.yaml` builds one application image for API, Worker and Beat, with PostgreSQL 16 and Redis 7; development DB and Redis have named volumes, exposed ports bind to loopback. Worker concurrency is four.
- API startup executes Alembic migrations before Uvicorn. The private load stack (`compose.load.yaml`) waits for API health before Worker/Beat start; the ordinary stack waits for DB/Redis health instead.
- SQLAlchemy uses a pooled synchronous engine with short-lived sessions; worker child processes reset inherited database and Redis connections. Celery uses JSON messages, late acknowledgements, worker-loss rejection and prefetch one.
- The documented Railway deployment uses the same Dockerfile for separate API, Worker and Beat services, private PostgreSQL/Redis, a public HTTPS API and a pre-deploy migration. Actual hosted settings are not declared as infrastructure-as-code in the repository.

## 3. Data model and ownership

### PostgreSQL: durable source of truth

| Table | Contents and constraints |
|---|---|
| `users` | UUID PK, unique email, nullable password hash, constrained customer/restaurant/rider/admin role |
| `restaurants` | User ID PK/FK, bounded restaurant coordinates |
| `riders` | User ID PK/FK, capacity (default 2), active count; positive capacity and count within capacity |
| `orders` | UUID PK, customer/restaurant/rider FKs, status, amount, delivery coordinates, paid/created/updated timestamps; unique (customer_id, idempotency_key) |
| `payment_events` | Event ID PK, order ID unique FK, positive amount, creation timestamp |
| `dispatch_intents` | Order ID PK/FK, creation time, next attempt time (indexed), publication lease timestamp |
| `dispatch_offers` | Offer UUID PK, order/rider FKs, status, creation/expiry timestamps; partial unique indexes for PENDING and ACCEPTED per order |

Order checks require a positive NUMERIC(12,2) total, valid status, paired valid delivery coordinates (or both null), payment for accepted-and-later states and assignment for pickup/delivery. Paid cancellation is prohibited. FK constraints do not independently enforce that profile roles or order ownership are semantically correct.

The migration chain is `b945bf27176d` → `f3141fb9142e` → `c3f2a173e991`. The last revision adds the retry schedule and offer indexes.

### Redis: operational data, not assignment authority

| Key / logical DB | Purpose |
|---|---|
| DB 0, `riders:geo` | Rider longitude and latitude via GEOADD/GEOSEARCH |
| DB 0, `riders:last_seen` | Sorted set of server-side heartbeat timestamps; riders are offline after 60 seconds without a fresh update |
| DB 2 | Celery broker in both Compose configurations |

Location and heartbeat are written in one Redis transaction; proximity and freshness are advisory and rechecked against SQL capacity/assignment. Redis data can be rebuilt from new heartbeats. It does not replace PostgreSQL's final assignment decisions.

Evaluator provisioning flushes users and profiles inside a SQL transaction, initializes Redis for riders, then commits; on failure it rolls back SQL and attempts Redis compensation. There is no distributed atomic commit.

## 4. Order lifecycle

`PLACED → ACCEPTED → READY → PICKED_UP → DELIVERED`

| Action | Authorization and condition |
|---|---|
| Create | Customer only; customer ID is derived from JWT; begins PLACED |
| Accept | Owning restaurant/admin; payment confirmed |
| Mark READY | Owning restaurant/admin; previously ACCEPTED |
| Assign rider | Valid offer acceptance; order remains READY |
| Pick up | Assigned rider/admin; READY with a rider |
| Deliver | Assigned rider/admin; PICKED_UP; release capacity in the same transaction |
| Cancel | Owning customer/restaurant or admin; unpaid PLACED only |

DELIVERED and CANCELLED are terminal. Payment sets `paid_at`, not order status. READY and its dispatch intent commit together. Status updates lock the order row before checking the transition.

Order creation uses PostgreSQL INSERT ON CONFLICT DO NOTHING RETURNING against the customer/key unique constraint. An identical retry returns the existing order (200 rather than 201); a changed restaurant, total or delivery location returns 409. Concurrent conflicting inserts wait on the database constraint rather than relying on a pre-insert check.

Authentication uses Argon2 password hashing and HS256 JWTs with issuer, subject and expiry validation. Roles come from the current SQL user record; authorization is not delegated to token-supplied roles. The evaluator hook is explicitly feature-flagged, returns JWTs for non-admin synthetic actors and is unauthenticated when enabled.

## 5. Dispatch and concurrency

### Durable scheduling

1. Marking an order READY persists a dispatch intent in the same SQL transaction; HTTP does not wait for the rider to be found.
2. Beat enqueues `dispatch.scan` every second. A worker claims up to 500 due, unassigned READY intents with `SELECT FOR UPDATE SKIP LOCKED` on intent rows, sets a five-second publication lease and commits.
3. The scanner publishes `dispatch.one` tasks. A lost publish becomes eligible after lease expiry; `published_at` records a claim, not proof of broker delivery.
4. Each dispatch job opens a fresh transaction, locks the order and rechecks READY, unassigned state, its intent and due time. Duplicate or obsolete tasks become no-ops.

### Candidate selection and reservation

- Check a pending offer under the order lock; if unexpired, wait until its expiry. Otherwise mark it EXPIRED before creating another.
- Redis GEOSEARCH returns nearby riders (default radius 5 km), nearest first, then filters missing/stale heartbeats. New candidates precede previously offered riders; among previously offered candidates, least-recently-offered wins.
- Try the rider row lock with SKIP LOCKED; skip unavailable, offline or full riders. Count the rider's unexpired pending offers in addition to active assignments, so capacity is reserved even before acceptance.
- Insert a PENDING offer expiring in 30 seconds; update the intent's next attempt to that expiry. If no eligible candidate exists, retry after three seconds. Workers do not sleep waiting for acceptance.

### Accepting an offer

1. Verify offer ownership; lock the order, refresh offer state, then lock the rider. Order-before-rider locking is consistent with dispatch and delivery.
2. Return the existing order on retry of an already ACCEPTED offer for the same assigned rider. Otherwise require unassigned READY, a still-PENDING unexpired offer, available capacity and an online rider.
3. Set order.rider_id, increment rider.active_order_count and mark the offer ACCEPTED, then commit together. A late/invalid acceptance returns 409 rather than assigning a second rider.
4. Partial unique indexes enforce at most one PENDING and one ACCEPTED offer per order. The counter CHECK constraint is a backstop; the lock and reservation logic enforce the multi-row capacity rule.

A crash before SQL commit rolls back a dispatch/acceptance transaction. A committed result is safe to retry; scanned intents remain recoverable independently of the Redis broker queue. There is no exactly-once delivery promise or fixed assignment-time guarantee.

## 6. Payment webhook and idempotency

`POST /api/payments/webhook` verifies `X-Signature: t=<unix seconds>,v1=<hex digest>`, using HMAC-SHA256 over the ASCII timestamp, a dot and the original raw body. Constant-time comparison and a configurable 300-second default absolute timestamp tolerance reject forged/stale requests. The signing secret is supplied through environment configuration.

- Only `payment.succeeded` events with a valid ID, order ID and amount pass schema validation. Parse after signature verification; synchronous SQL work runs in a thread pool with a separate transaction.
- Lock the order. An identical event ID/order/amount is acknowledged as already processed; conflicting reuse is rejected. Cancelled orders, mismatched totals and payment by a different event after payment are rejected.
- Insert the payment event with a conflict-safe event ID insert, set `paid_at` and commit atomically. The unique order ID on payment_events prevents two successful events for one order.
- Payment and cancellation acquire the same order lock, serializing races. A timestamp window alone would not deduplicate valid retries; durable event IDs do.

This is a mock-provider webhook, not a payment gateway: no refunds, reconciliation or authoritative product pricing.

## 7. Tracking and AI support

- `GET /api/orders/{order_id}/track` is SSE for the owning customer or admin. Authorize before opening the stream; send an initial snapshot, poll PostgreSQL and Redis every two seconds via a thread pool and emit changed snapshots. Recheck authorization on each poll.
- Snapshots contain status, rider location/state, ETA, delay reason and update time. Missing, stale or unavailable Redis location is explicit, with no fabricated coordinates. Terminal orders, disconnects and SQL/authorization errors end the stream; the polling loop emits idle heartbeats after 15 seconds of silence.
- Reconnection gets a fresh snapshot, not historical replay. ETA uses Haversine distance × 1.3, assumed 20 km/h and a two-minute pickup buffer for READY; after pickup it uses rider-to-delivery distance. Delivered returns 0, unavailable estimates return null. No traffic/routing provider.
- `POST /api/support/ask` checks customer ownership before provider access. Optional Gemini (default `gemini-3.1-flash-lite`) receives the question and `get_order_context` tool schema, not direct database access. Validate one tool call and allow only tracking/delay/both.
- The backend fetches fresh authorized facts again and renders text from actual status, coordinates, ETA and rule-based delay classification. It does not rely on generated status prose. Missing credentials, provider failures or invalid tool responses select a keyword-based intent fallback (`source=fallback` instead of `llm_tool`).
- Temporary provider 502/503/504 errors have up to three total attempts with backoff/jitter; the default 15-second HTTP timeout is not an end-to-end request deadline.

## 8. Key trade-offs

| Choice | Reason | Cost |
|---|---|---|
| Modular monolith + separate Celery processes | Clear boundaries with one codebase/image | Shared release cycle; separate process operations |
| PostgreSQL row locks and constraints | Protect durable assignment/payment facts under concurrent requests | Lock contention and transaction discipline |
| Redis GEO + heartbeat | Efficient nearby and recent rider lookup | Stale data; cross-store consistency is not atomic |
| Periodic durable-intent scan | Recover work after broker or worker failures | Polling overhead, lease/retry delay and queue contention |
| SSE + polling | Simple one-way updates and current-state reconnection | Repeated reads per subscriber; no historical replay |
| Deterministic answers + optional LLM classification | Prevent fabricated order facts and tolerate provider errors | Limited conversational flexibility; provider latency |
| SQL-backed role checks and synchronous sessions | Current role/ownership and explicit transactions | Per-request DB lookup; blocking work consumes threads |

## 9. Failure cases and known limitations

| Failure / limitation | Current behavior |
|---|---|
| Worker or broker unavailable | READY intent stays in PostgreSQL; scan can retry after services recover. No recovery-time guarantee. |
| Redis location outage or restart | Location updates can return 503; stale/missing/unavailable tracking location is not fabricated. Fresh rider heartbeats restore candidate data. |
| PostgreSQL unavailable | Readiness fails; durable writes cannot complete normally; tracking errors close streams. |
| Expired offer / competing acceptance | Reject an invalid new acceptance with 409; preserve an already accepted idempotent result. |
| API redeploy / disconnected SSE | Clients reconnect and request current state; no event replay. |
| Evaluator cross-store failure | Best-effort Redis compensation; a crash or failed cleanup can leave stale members. No periodic stale-entry reconciliation. |
| Authentication and abuse | No refresh/revocation list, general rate limiting or evaluator authentication when its feature flag is enabled. |
| Privacy and delivery | Customer question is sent to the optional provider; no traffic data, real payment provider, route-aware batching or surge-aware assignment. |

`/health` checks process liveness; `/ready` checks PostgreSQL, Redis, broker connectivity and at least one responding Celery worker. Readiness does not prove Beat is scheduling, offers are flowing or queues are draining. Ordinary Compose can start workers before API migrations finish; perform migrations before releasing distributed workers/API. The documented hosted single-instance setup has no automatic failover.

## 10. Verification and scaling to 50,000 orders/day — untested

### Verification and operational scope

| Committed local benchmark | 200 orders | 300 orders |
|---|---:|---:|
| Riders / deadline | 100 / 120 s | 100 / 120 s |
| Elapsed | 61.643 s | 91.742 s |
| Delivered | 200 | 300 |
| READY request to accept response P95 | 1.989 s | 2.316 s |
| Confirmed double assignments | 0 | 0 |
| Max sampled assignment / capacity violations | 0 / 0 | 0 / 0 |
| Final active rider slots | 0 | 0 |

Sources: [200-order JSON](benchmarks/load-200-results.json), [300-order JSON](benchmarks/load-300-results.json). The simulator uses genuine HTTP/Celery requests, private PostgreSQL/Redis, four Celery worker processes, moving riders and prompt synthetic deliveries. It samples SQL invariants approximately once per second; this is not a real delivery workload or continuous proof.

Prior repository documentation records 151 passing regression tests and an isolated Railway replica retest (300 orders, 100 riders, 104.782s, P95 17.227s, zero recorded assignment/capacity violations). The replica was separate from the live evaluation service; its raw JSON is not in benchmarks/. The recorded summary reports 102 audit samples, peak DB connections of 14, lock waits of 1, due intents of 7 and default-queue waiting messages of 2 (excluding reserved/running tasks). An earlier cross-region trial failed its deadline; service placement was changed before the passing retest, but the comparison does not establish a sole cause. The documented public smoke run includes SSE and a live tool call. These reported results were not rerun for this rewrite.

### Scaling analysis (proposed, not implemented or validated)

- 50,000 orders/day averages about 0.58 orders/s over 24 hours; this is neither peak demand nor HTTP request rate. Reproduce realistic arrival bursts, preparation/travel times, rider density and concurrent tracking sessions before sizing infrastructure.
- API and worker processes can be scaled independently in principle. Keep one Beat scheduler and migrate once before rollout; measure SQL connection use, lock contention, queue lag, due-intent age and assignment latency as worker count grows.
- At N active SSE connections, two-second polling implies roughly N/2 snapshot reads per second before initial requests, excluding other traffic. Measure read/connection pressure; shared subscriptions or Redis Pub/Sub could reduce duplicate work but are not currently implemented.
- Validate sustained and peak loads, invariant audits and outages/restarts on a separate environment with production-comparable resources. Add monitoring and DB/Redis backup/failover as supported by the hosting environment; do not infer durability or availability from the local pass.

**Not verified from the repository:** current Railway replica counts, resource limits, private networking, backup configuration, current public availability, actual provider reliability, raw hosted benchmark logs, official evaluator results, sustained/peak throughput, concurrent SSE capacity and recovery times. No new tests or deployments were run during this documentation review.
