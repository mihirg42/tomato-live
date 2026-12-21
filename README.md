# Tomato Live

Tomato Live is a backend for order dispatch and live delivery tracking, developed for the India AI Open Round 2 competition. The design targets a city handling 50,000 orders per day, with safe concurrent rider assignment, live tracking, and grounded AI customer support.

**Current status:** Day 1 foundation implemented in the working tree. Order processing, dispatch, tracking and AI support are planned, not yet implemented. See [ARCHITECTURE.md](ARCHITECTURE.md) for the design and its current limitations.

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
| Planned | Celery dispatch workers, SSE tracking, LLM tool calling |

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

Initial migration: `b945bf27176d`, creating `users`, `restaurants` and `riders`.

## API usage

| Method | Endpoint | Authorization |
|---|---|---|
| GET | `/health` | Public; API liveness |
| GET | `/ready` | Public; basic PostgreSQL and Redis connectivity |
| POST | `/api/auth/login` | Email and password |
| GET | `/api/auth/me` | Valid JWT bearer token |
| POST | `/api/eval/actors` | Available only if evaluation is explicitly enabled |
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

## Testing

The Day 1 suite uses real PostgreSQL and Redis services. Use the dedicated local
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
rollback/compensation. Full integration execution must be verified locally.

## Feature status

| Requirement | Current state |
|---|---|
| M1 Authentication, authorization, validation | JWT login, current-user endpoint, role/ownership utilities and common error handling implemented; resource authorization awaits business routes |
| Evaluator actor hook | Implemented with guarded provisioning and initial Redis location/heartbeat data |
| M2 Order lifecycle and idempotency | Planned |
| M3 Rider location ingestion and nearby search | Initial location data only; periodic ingestion, search and offline exclusion planned |
| M4 Asynchronous dispatch and concurrency | Planned |
| M5 Live tracking and ETA | Planned |
| M6 Signed payment webhook | Planned |
| M7 Grounded AI support | Planned |
| Engineering quality | Initial migrations, tests, Dockerfile and Compose configuration present; full verification and deployment pending |

## Deployment

The local Compose configuration is for development. A competition deployment needs a reachable HTTPS web service, durable PostgreSQL, Redis compatible with the chosen GEO/queue features, a background worker and SSE support. Inject deployment secrets through the hosting environment; run schema migrations during release. Keep the evaluator feature flag enabled only on the competition evaluation environment.

No live deployment URL is recorded yet.
