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
