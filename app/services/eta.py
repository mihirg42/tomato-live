from math import asin, ceil, cos, radians, sin, sqrt

EARTH_RADIUS_KM = 6371
ROAD_DISTANCE_MULTIPLIER = 1.3
AVERAGE_SPEED_KMPH = 20
PICKUP_BUFFER_MINUTES = 2


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    phi1 = radians(lat1)
    phi2 = radians(lat2)

    delta_phi = radians(lat2 - lat1)
    delta_lambda = radians(lng2 - lng1)

    a = sin(delta_phi / 2) ** 2 + cos(phi1) * cos(phi2) * sin(delta_lambda / 2) ** 2

    return 2 * EARTH_RADIUS_KM * asin(sqrt(min(1.0, max(0.0, a))))


def travel_minutes(distance_km: float) -> int:
    road_distance = distance_km * ROAD_DISTANCE_MULTIPLIER

    return ceil(road_distance / AVERAGE_SPEED_KMPH * 60)


def estimate_eta(
    status: str,
    rider: tuple[float, float] | None,
    restaurant: tuple[float, float] | None,
    delivery: tuple[float, float] | None,
) -> int | None:

    if status == "DELIVERED":
        return 0

    if status == "CANCELLED":
        return None

    if rider is None or delivery is None:
        return None

    if status == "PICKED_UP":
        return travel_minutes(haversine_km(*rider, *delivery))

    if status == "READY" and restaurant is not None:
        distance = haversine_km(*rider, *restaurant) + haversine_km(
            *restaurant, *delivery
        )

        return travel_minutes(distance) + PICKUP_BUFFER_MINUTES

    return None
