import logging
from time import time
from uuid import uuid4

from redis.exceptions import RedisError
from sqlalchemy.orm import Session

from app.core.security import create_access_token
from app.db.redis import redis_client
from app.models import Restaurant, Rider, User, UserRole
from app.schemas.evaluator import (
    ActorResponse,
    CreateActorsRequest,
    CreateActorsResponse,
    RiderActorResponse,
)

logger = logging.getLogger(__name__)

RIDER_GEO_KEY = "riders:geo"
RIDER_HEARTBEAT_KEY = "riders:last_seen"


def create_actors(
    db: Session,
    request: CreateActorsRequest,
) -> CreateActorsResponse:

    riders = []
    restaurants = []
    customers = []
    profiles = []

    redis_started = False
    try:
        with db.begin():

            # Create rider users and collect rider profiles
            for _ in range(request.riders):
                user_id = uuid4()

                db.add(
                    User(
                        id=user_id,
                        name=f"Rider {user_id}",
                        email=f"{user_id}@example.invalid",
                        role=UserRole.RIDER.value,
                    )
                )

                profiles.append(
                    Rider(
                        user_id=user_id,
                        capacity=request.rider_capacity,
                        active_order_count=0,
                    )
                )

                riders.append(
                    RiderActorResponse(
                        id=user_id,
                        token=create_access_token(user_id),
                        capacity=request.rider_capacity,
                    )
                )

            # Create restaurant users and collect restaurant profiles
            for _ in range(request.restaurants):
                user_id = uuid4()

                db.add(
                    User(
                        id=user_id,
                        name=f"Restaurant {user_id}",
                        email=f"{user_id}@example.invalid",
                        role=UserRole.RESTAURANT.value,
                    )
                )

                profiles.append(
                    Restaurant(
                        user_id=user_id,
                        latitude=request.near.lat,
                        longitude=request.near.lng,
                    )
                )

                restaurants.append(
                    ActorResponse(
                        id=user_id,
                        token=create_access_token(user_id),
                    )
                )

            # Create customer users
            for _ in range(request.customers):
                user_id = uuid4()

                db.add(
                    User(
                        id=user_id,
                        name=f"Customer {user_id}",
                        email=f"{user_id}@example.invalid",
                        role=UserRole.CUSTOMER.value,
                    )
                )

                customers.append(
                    ActorResponse(
                        id=user_id,
                        token=create_access_token(user_id),
                    )
                )

            # Insert all users before inserting dependent profiles
            db.flush()

            # Add rider and restaurant profiles to the session
            db.add_all(profiles)

            # Force SQL constraints to be checked before touching Redis.
            db.flush()

            if riders:
                redis_started = True
                _initialize_rider_locations(riders, request)

    except Exception:
        # PostgreSQL rolls back on Redis failure. If Redis wrote data before
        # the error, or PostgreSQL commit fails, remove this batch's keys.
        if redis_started:
            try:
                _remove_rider_locations(riders)
            except RedisError as cleanup_error:
                logger.error(
                    "Evaluator Redis compensation failed (%s); "
                    "stale entries must be reconciled",
                    type(cleanup_error).__name__,
                )
        raise

    return CreateActorsResponse(
        riders=riders,
        restaurants=restaurants,
        customers=customers,
    )


def _initialize_rider_locations(riders, request):
    timestamp = time()
    with redis_client.pipeline(transaction=True) as pipeline:
        for rider in riders:
            pipeline.geoadd(
                RIDER_GEO_KEY,
                [request.near.lng, request.near.lat, str(rider.id)],
            )
            pipeline.zadd(RIDER_HEARTBEAT_KEY, {str(rider.id): timestamp})
        pipeline.execute()


def _remove_rider_locations(riders):
    rider_ids = [str(rider.id) for rider in riders]
    with redis_client.pipeline(transaction=True) as pipeline:
        pipeline.zrem(RIDER_GEO_KEY, *rider_ids)
        pipeline.zrem(RIDER_HEARTBEAT_KEY, *rider_ids)
        pipeline.execute()
