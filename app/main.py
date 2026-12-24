from fastapi import FastAPI, HTTPException
from celery.exceptions import CeleryError
from kombu.exceptions import OperationalError
from redis.exceptions import RedisError
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.core.config import settings
from app.celery_app import celery_app
from app.db.redis import redis_client
from app.db.session import engine
from app.api.auth import router as auth_router
from app.api.evaluator import router as evaluator_router
from app.core.errors import register_error_handlers
from app.api.order import router as order_router
from app.api.payment import router as payment_router
from app.api.rider import router as rider_router
from app.api.tracking import router as tracking_router
from app.api.support import router as support_router

app = FastAPI(
    title=settings.app_name,
    version="0.1.0",
)


@app.get("/health", tags=["Health"])
def health_check():
    return {"status": "ok"}


def check_celery_ready() -> bool:
    """Require a broker connection and a reply from at least one worker."""
    with celery_app.connection_for_write(
        connect_timeout=1,
        transport_options={"socket_connect_timeout": 1, "socket_timeout": 2},
    ) as connection:
        connection.ensure_connection(max_retries=0)
        replies = celery_app.control.ping(
            connection=connection,
            timeout=1.0,
            limit=1,
        )
    return any(
        result.get("ok") == "pong"
        for reply in replies
        for result in reply.values()
        if isinstance(result, dict)
    )


@app.get("/ready", tags=["Health"])
def readiness_check():
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))

        redis_client.ping()

    except (SQLAlchemyError, RedisError):
        raise HTTPException(
            status_code=503,
            detail="Required dependency unavailable",
        )

    try:
        if not check_celery_ready():
            raise HTTPException(503, "No Celery worker responded")
    except (OperationalError, RedisError, OSError, CeleryError):
        raise HTTPException(503, "Celery broker or worker unavailable")

    return {
        "status": "ready",
        "database": "ok",
        "redis": "ok",
        "celery": "ok",
    }


app.include_router(auth_router)
app.include_router(evaluator_router)
register_error_handlers(app)
app.include_router(order_router)
app.include_router(payment_router)
app.include_router(rider_router)
app.include_router(tracking_router)
app.include_router(support_router)
