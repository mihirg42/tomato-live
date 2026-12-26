# AI Usage Disclosure

**Project:** Tomato Live — Order Dispatch and Live Tracking Backend  
**Developer:** Mihir Gupta  
**Event:** India AI Open, Round 2 — December 2026

## Development approach

I used ChatGPT as a technical mentor, implementation assistant and review
partner throughout development. AI contributed implementation drafts and
patches, test generation, debugging, design guidance and documentation,
including routine backend setup. This summary focuses on the most
technically significant contributions rather than listing every interaction.

I worked through the milestones incrementally, applied and reviewed the
proposed changes, ran the services and test scenarios, investigated failures
with AI assistance, and asked follow-up questions about the underlying code,
security and concurrency behavior.

## Significant AI-assisted engineering

| Area | AI contribution |
| --- | --- |
| Transactional correctness and concurrency | Implementation guidance, code and tests for database-backed idempotency, legal order transitions, row locking, rider capacity reservation, expiring offers and concurrent assignment. |
| Reliable asynchronous dispatch | Design and implementation assistance for durable dispatch intents, Celery retry/publication leases, Redis GEO candidate selection and heartbeat freshness. |
| Security and payment integrity | Implementation and review of JWT authentication, authorization, HMAC verification over the raw request body, timestamp checks, payment deduplication and race-condition tests. |
| Real-time tracking and AI support | Implementation assistance for SSE snapshots and reconnect behavior, heuristic ETA, grounded Gemini tool calls, deterministic rendering and provider failure fallback. |
| Verification and deployment | Generated integration tests, synthetic load simulator, SQL consistency audits, Railway deployment and smoke-test patches; helped diagnose environment, database, network and dispatch issues. |

## My practical work and decisions

- Applied the implementation incrementally and used Git checkpoints to review
  changes. Worked through explanations of transactions, constraints,
  concurrency, authentication, queues and tool calling.
- Configured local Docker, PostgreSQL and Redis, ran regression tests and
  exercised order and payment flows. Investigated evaluator insertion-order
  errors and corrected the issue using the reviewed fix.
- Ran the 200-order and 300-order synthetic benchmarks with 100 riders and
  reviewed the assignment and capacity invariants.
- Selected Railway after AWS access problems, configured the separate
  API, Worker and Beat services and their dependencies, and switched the
  configured AI provider model to Gemini 3.1 Flash-Lite.
- Ran public deployment smoke tests, investigated intermittent timeouts
  and missing offers, and verified a successful end-to-end flow including
  a live Gemini tool call and SSE delivery updates.

## Verification evidence

- 151 regression tests passed. AI also independently reran the suite against
  isolated local PostgreSQL and Redis services.
- Committed local synthetic benchmarks delivered 200 orders in 61.643 seconds
  and 300 orders in 91.742 seconds, with zero confirmed double assignments
  and zero sampled assignment or capacity violations.
- An AI-assisted, isolated Railway replica retest delivered 300 orders with
  100 riders in 104.782 seconds, within the 120-second benchmark, with no
  recorded assignment or capacity violations.
- A successful public smoke run covered payment, dispatch, tracking and
  grounded support. Earlier failures were investigated; their exact root
  cause was not conclusively established.

The hosted replica benchmark is not a guarantee of sustained primary
deployment capacity. AI-generated suggestions were not assumed correct,
and credentials and signing secrets are excluded from this disclosure.
