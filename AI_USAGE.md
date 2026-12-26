# AI Usage Disclosure

**Project:** Tomato Live — Order Dispatch and Live Tracking Backend
**Author:** Mihir Gupta
**Development period:** India AI Open Round 2, December 2026

## Overview

ChatGPT was used substantially as a technical mentor, implementation assistant, debugging partner and documentation assistant. It generated proposed implementation code, explained design and security decisions, suggested test cases, and helped troubleshoot errors. I used these suggestions while building the project locally and asked follow-up questions to understand the underlying concepts. AI assistance does not imply that all suggested code was correct or that all features have been successfully tested.

## Day 1 — 21 December 2026: Backend foundation

| Area | AI assistance received | Application and verification |
|---|---|---|
| Requirements and architecture | Interpreted the competition brief, proposed a modular monolith with a separate Celery worker, selected the initial stack, and explained trade-offs. | The initial FastAPI, PostgreSQL and Redis implementation is present. Dispatch, payment, tracking and AI support remain planned at this checkpoint. |
| Project setup | Suggested the layout, dependency installation, Pydantic Settings configuration, Dockerfile, Compose configuration and Git workflow. | I configured the local development environment and completed the foundation milestones. |
| Database and migrations | Proposed SQLAlchemy actor models, database constraints, UUIDs, per-request sessions, Redis client configuration and Alembic setup. | I generated migration `b945bf27176d`; ChatGPT reviewed its table definitions, constraints and downgrade order. |
| Authentication | Suggested Argon2 password hashing, dummy-hash handling, JWT signing/verification, current-role lookup, login and current-user API routes, and authorization helpers. | I implemented the proposed code and asked questions about JWT secrets, dummy passwords, authentication and authorization. |
| Evaluator endpoint | Generated request/response schemas, the environment-controlled evaluator route, actor creation service, initial rider locations and heartbeat data. | The first implementation returned HTTP 500. ChatGPT inspected commit `23cbc97fb36ad68fb831c6e64d08df4f2d062277`, reproduced a foreign-key insertion-order failure in an isolated SQLite test with FK enforcement and mocked Redis, and proposed staged flushing of parent users before dependent profiles. I applied the correction. |
| Troubleshooting | Helped resolve a Docker CLI PATH issue, PostgreSQL port collision and confusion between an existing local database and a Docker database. | I confirmed my original CareerFlow databases reappeared after resolving the port conflict. Tomato Live now uses host port 5433 instead of 5432; internal PostgreSQL remains on 5432. |
| Testing | Suggested pytest integration cases for health/readiness, JWT authentication, evaluator generation and malformed requests. | The test file exists; a complete real PostgreSQL/Redis test run has not yet been recorded in this disclosure. The staged insertion fix passed the isolated test described above, not a full production-equivalent integration test. |
| Documentation | Drafted README.md, ARCHITECTURE.md and this disclosure, distinguishing current implementation from planned features. | I copied the project documentation into the repository. |

## Verification and limitations

- AI-generated suggestions were not assumed correct. The evaluator foreign-key bug is an example of code that required diagnosis and revision.
- Database correctness and security must be validated with real services, including negative and concurrency tests as the relevant features are added.
- The initial actor migration was reviewed by inspecting its code; that review is distinct from executing migrations and testing the API.
- No claim is made here that the complete competition system, load tests or live deployment are finished.
- Credentials, JWT signing secrets and real tokens are excluded from this document.

## Subsequent development

This log will be appended with the actual AI assistance, changes accepted or rejected, debugging outcomes and verification performed on each later development day. It should be reviewed against the final Git history and test evidence before submission.


### Day 1 follow-up code review (22 December 2026)

ChatGPT reviewed commit `7b2a50fca43a90e6a4b87967007f82f6bf0cfdde` and
prepared fixes for explicit test database isolation, authentication/authorization
negative cases, evaluator database rollback and best-effort Redis compensation,
safer diagnostic logging, user script input validation, and direct dependency
cleanup. The proposed changes require local PostgreSQL/Redis integration tests
and a fresh Docker build before they are considered verified. Compensation is
not a distributed transaction and does not guarantee recovery after a crash.


## Day 2 — 22 December 2026: Order management and payments

ChatGPT proposed the order, payment event and dispatch intent models,
constraints, request schemas, database-backed idempotency and transition
authorization. I implemented these incrementally and discussed composite
unique constraints, row locking, atomicity, rider capacity reservation,
transactional outbox, cancellation/payment races, HMAC signing, raw HTTP
bytes, event replay protection, async/await and thread pool execution.

- Reviewed migration and order model commit `360b8dd48a2dec56de87c0df250654f14069459f`; local migration head and Alembic check verified.
- Reviewed order API commit `3e0acd2081f03c3b41ac4e4a30020eb3d2d22258`; 14 independent isolated checks passed including concurrent idempotency.
- Reviewed state machine commit `493f49d2bce253a0b006193360ba77cd2a0ab672`; 19 isolated checks passed including READY and delivery races with seeded payment/assignment. Actual dispatch remains planned.
- Reviewed webhook commit `d80e203a9d8336d857b499606c46ecec7040b736`; 25 isolated verification checks passed including signature, freshness, raw body validation, concurrent payment deduplication and cancellation race.
- ChatGPT prepared the Day 2 test additions, two minor signature/script refinements and documentation updates. All 56 permanent tests passed on a staged working-tree copy using my dedicated local PostgreSQL test DB and Redis DB 1 (2.49 seconds, one Starlette TestClient dependency deprecation warning). Existing development data was not used. Final commit and user-side rerun remain to be reviewed.

AI assistance includes code generation and independent test execution; no actual payment gateway or public deployment is verified. Competition schemas not fully specified in the brief, cancellation rules, currency units and five-minute tolerance are documented implementation choices. No actual credentials are included.

### Day 3 — AI-assisted implementation draft

AI proposed the rider location API, offer schema/migration, candidate filtering, transactional reservation and acceptance, Celery Beat publication lease, and integration tests. Review every change and explain the lock ordering, retry lease, expiry behavior and Redis/SQL consistency limitations. Record actual test and live worker evidence after running them; generated code alone is not proof of implementation.


## Day 4 — 24 December 2026: Live tracking and grounded AI support

ChatGPT assisted with tracking snapshots, Haversine-based ETA, delay
classification, the authenticated SSE generator and the customer-only support
endpoint. It explained async generators, thread pools, polling and Redis
Pub/Sub trade-offs, tool schemas and API integration. Gemma
(`gemma-4-26b-a4b-it`) was initially chosen by the developer; the implementation uses the
Google REST API, validates tool calls and renders factual answers locally.
The model is not given direct access to the database.

- Reviewed amended support commit `7fa868cb7165e1d7f4e0518592a0fbcdfaae3f7b`;
  108 repository tests passed using guarded PostgreSQL/Redis services.
- AI generated a patch for the combined tracking/delay intent and its tests.
- AI prepared Day 4.5 regression tests and documentation; 151 tests passed
  in a staged copy (43 additional Day 4 cases). The tests used isolated
  PostgreSQL/Redis and simulated LLM responses, without modifying the
  development database or requiring a real API key.
- A live Google request had returned HTTP 503 during development. The
  retry/fallback implementation is covered by simulated failures; successful
  live Gemma function calling, production load and deployment are not claimed
  by the staged test results.

Review the patch, rerun the suite, and record actual deployment/provider
evidence separately before submission.

### Provider configuration change — 25 December 2026

The developer switched the configured model from `gemma-4-26b-a4b-it`
to Gemini 3.1 Flash-Lite (`gemini-3.1-flash-lite`). The switch is reflected
in the local application settings and environment example. ChatGPT prepared
documentation updates to reflect the change. The Google GenerateContent REST
integration, allowlisted tool intents, authorization, deterministic rendering,
and fallback design remain unchanged.

The earlier HTTP 503 and read-timeout observations relate to the previous
Gemma integration. The 151-test Day 4 regression result used simulated
provider responses and does not establish live Gemini 3.1 Flash-Lite behavior.
Record successful live tool calls and observed latency separately before
claiming provider verification.

## Day 5 — 26 December 2026: Load testing, reliability and public deployment

- ChatGPT helped implement the guarded local load simulator, percentile
  and SQL audit logic, test workflow, and interpret the 200/300-order
  benchmark results. The committed JSON results show zero confirmed double
  assignment and capacity violations; synthetic throughput is not a
  production scalability claim.
- ChatGPT proposed local reliability diagnostics and fault-injection checks.
  I ran the local recovery scenarios and reported successful results; the
  optional reliability script and notes were not included in the public
  repository.
- After AWS access problems, I chose Railway Hobby. ChatGPT helped design
  five services, private database/broker references, migration pre-deploy,
  HTTPS configuration and the Psycopg URL compatibility patch. I configured
  and deployed the services.
- ChatGPT generated the Railway deployment patch and public smoke script.
  It reviewed commit `a9f8fcc1f5a743fa411b2eab7eef87a7794167dc` and
  independently reran 151 local tests (3.62s), checked Python syntax,
  database URL normalization and the SSE event parser. No live deployment
  was independently executed by ChatGPT during that review.
- I ran the public smoke test. Earlier attempts had a read timeout and
  unmatched-offer timeout. ChatGPT explained how an older READY order may
  reserve a new rider's capacity and suggested isolating the test location.
  I changed the smoke-test coordinates and reported a successful run
  (60.99s wall time) including `source=llm_tool` and SSE delivery updates.
  The exact cause of the earlier failures was not independently confirmed.
- ChatGPT explained test login creation, restart checks and SSE
  heartbeats/reconnection, and prepared the final documentation patch.
  Manual login/restart/reconnection results must be recorded separately
  once confirmed. No credentials, JWTs or payment signing keys are
  included in the documentation.
