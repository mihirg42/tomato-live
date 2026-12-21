"""Fail closed before importing any application modules."""

import os
from secrets import token_hex
from urllib.parse import urlsplit

import pytest


def _local_url(name, scheme, port, path):
    value = os.environ.get(name, "")
    try:
        url = urlsplit(value)
        valid = (
            url.scheme == scheme
            and url.hostname in {"localhost", "127.0.0.1"}
            and url.port == port
            and url.path == path
            and not url.query
            and not url.fragment
        )
    except ValueError:
        valid = False

    if not valid:
        raise pytest.UsageError(
            f"{name} must explicitly target the local test service "
            f"on port {port} at {path}. See README.md."
        )

    return value


# Do not fall back to DATABASE_URL, REDIS_URL or .env.
database_url = _local_url(
    "TEST_DATABASE_URL", "postgresql+psycopg", 5433, "/tomato_test"
)
redis_url = _local_url("TEST_REDIS_URL", "redis", 6379, "/1")

os.environ.update(
    DATABASE_URL=database_url,
    REDIS_URL=redis_url,
    JWT_SECRET=token_hex(32),
    ENABLE_EVAL_ENDPOINTS="true",
)

# Recheck parsed settings before the engine or Redis client can be imported.
from app.core.config import settings

if (
    settings.database_url != database_url
    or settings.redis_url != redis_url
    or settings.jwt_secret.get_secret_value() != os.environ["JWT_SECRET"]
    or not settings.enable_eval_endpoints
):
    raise pytest.UsageError("Application settings did not resolve to the isolated test environment.")


@pytest.fixture(scope="session", autouse=True)
def migrate_test_database():
    """Migrate only after the explicit test URL guard has succeeded."""
    from pathlib import Path

    from alembic import command
    from alembic.config import Config

    root = Path(__file__).resolve().parents[1]
    config = Config(str(root / "alembic.ini"))
    config.set_main_option("script_location", str(root / "alembic"))
    command.upgrade(config, "head")
