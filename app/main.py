from fastapi import FastAPI, HTTPException
from redis.exceptions import RedisError
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.core.config import settings
from app.db.redis import redis_client
from app.db.session import engine
from app.api.auth import router as auth_router
from app.api.evaluator import router as evaluator_router
from app.core.errors import register_error_handlers
from app.api.order import router as order_router
from app.api.payment import router as payment_router
from app.api.rider import router as rider_router

app = FastAPI(
    title=settings.app_name,
    version="0.1.0",
)


@app.get("/health", tags=["Health"])
def health_check():
    return {"status": "ok"}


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

    return {
        "status": "ready",
        "database": "ok",
        "redis": "ok",
    }


app.include_router(auth_router)
app.include_router(evaluator_router)
register_error_handlers(app)
app.include_router(order_router)
app.include_router(payment_router)
app.include_router(rider_router)
