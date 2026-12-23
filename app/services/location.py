from time import time
from uuid import UUID

from app.core.config import settings
from app.db.redis import redis_client
from app.services.evaluator import RIDER_GEO_KEY, RIDER_HEARTBEAT_KEY

OFFLINE_SECONDS = 60


def update_location(rider_id: UUID, lat: float, lng: float) -> None:
    """Write location and server heartbeat together in Redis."""
    with redis_client.pipeline(transaction=True) as pipe:
        pipe.geoadd(RIDER_GEO_KEY, [lng, lat, str(rider_id)])
        pipe.zadd(RIDER_HEARTBEAT_KEY, {str(rider_id): time()})
        pipe.execute()


def is_online(rider_id: UUID) -> bool:
    seen = redis_client.zscore(RIDER_HEARTBEAT_KEY, str(rider_id))
    return seen is not None and time() - seen < OFFLINE_SECONDS


def nearby_riders(lat: float, lng: float) -> list[UUID]:
    """Return fresh Redis candidates in nearest-first order, not assignments."""
    members = redis_client.geosearch(
        RIDER_GEO_KEY, longitude=lng, latitude=lat,
        radius=settings.dispatch_radius_km, unit="km", sort="ASC",
    )
    if not members:
        return []
    timestamps = redis_client.zmscore(RIDER_HEARTBEAT_KEY, members)
    now = time()
    result = []
    for member, seen in zip(members, timestamps):
        if seen is not None and now - seen < OFFLINE_SECONDS:
            try:
                result.append(UUID(member))
            except ValueError:
                continue
    return result
