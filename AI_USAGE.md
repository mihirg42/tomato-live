# AI Usage Disclosure — Tomato Live

**Developer:** Mihir Gupta | **Event:** India AI Open Round 2, December 2026

## AI tools and their use

- **ChatGPT:** technical mentoring, architecture and implementation drafts/patches, debugging, test generation and documentation. Assistance covered backend setup, authentication, order/payment idempotency, concurrent rider assignment, durable Celery dispatch, SSE, ETA, grounded support, load testing and Railway deployment.
- **Gemini 3.1 Flash-Lite:** runtime tool-call classification for customer support; the backend retrieves authorized order facts and renders the answer, with a deterministic fallback. This is an application feature, not a claim that Gemini was used to write the code.

## My decisions and work

- Applied the implementation incrementally, used Git checkpoints, generated the initial actor migration, configured local Docker/PostgreSQL/Redis, and worked through the transaction, security and concurrency behavior.
- Selected Railway after AWS access problems and configured its API, Worker, Beat and dependent services. Switched the configured support model from Gemma to Gemini 3.1 Flash-Lite (`2afe424`).
- Ran regression tests, exercised order and payment flows, ran both local synthetic load benchmarks, and ran the public deployment smoke test. Investigated timeouts and missing rider offers with AI assistance.

## How AI output was checked

- Reviewed and applied proposed changes incrementally; tested integration, authorization, payment replay, concurrent dispatch and expiry/capacity behavior using isolated services.
- The recorded regression result was 151 passing tests, including an independent AI-assisted run against isolated PostgreSQL and Redis (`a9f8fcc`).
- The committed benchmark results (`9f468bd`) delivered 200 orders in 61.643s and 300 orders in 91.742s with 100 simulated riders, zero confirmed double assignments and zero sampled assignment/capacity violations.
- A documented, isolated Railway replica retest delivered 300 orders in 104.782s without recorded assignment/capacity violations; this was not the primary deployment. The public smoke test separately verified a successful payment-to-delivery flow, SSE updates and a live Gemini tool call.

## Where AI output required correction

- The initial AI-assisted evaluator actor implementation returned HTTP 500 because dependent profiles could be inserted before their parent users. ChatGPT reproduced the foreign-key failure in an isolated SQLite check with foreign keys enabled and mocked Redis. I applied the fix: flush users before adding/flushing profiles, then initialize Redis. The correction is in `165a6eb`.
- Earlier public smoke tests encountered read timeouts and missing rider offers. I investigated with AI assistance and changed the test coordinates; a subsequent run passed. The precise cause of the earlier failures was not conclusively established.

These synthetic and smoke-test results do not establish sustained production capacity. Git history records the changes, not the independent authorship of each line; no independently authored module is claimed without supporting information.
