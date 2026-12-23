from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from redis.exceptions import RedisError
from sqlalchemy.orm import Session

from app.core.security import (
    require_roles,
    require_owner_or_admin,
)
from app.db.session import get_db
from app.models import Rider, User, UserRole
from app.schemas.evaluator import Coordinates
from app.schemas.rider import OfferList
from app.schemas.order import OrderResponse
from app.services.location import update_location
from app.services.dispatch import accept_offer, list_offers

router = APIRouter(
    prefix="/api/riders",
    tags=["Riders"],
)

RiderUser = Annotated[
    User,
    Depends(require_roles(UserRole.RIDER, UserRole.ADMIN)),
]

Database = Annotated[
    Session,
    Depends(get_db),
]


def check_rider(db: Session, user: User, rider_id: UUID) -> None:

    require_owner_or_admin(user, rider_id)

    if db.get(Rider, rider_id) is None:
        raise HTTPException(404, "Rider not found")


@router.post("/{rider_id}/location")
def location(rider_id: UUID, request: Coordinates, user: RiderUser, db: Database):
    check_rider(db, user, rider_id)

    try:
        update_location(rider_id, request.lat, request.lng)
    except RedisError:
        raise HTTPException(
            503,
            "Location service unavailable",
        )

    return {"status": "ok"}


@router.get(
    "/{rider_id}/offers",
    response_model=OfferList,
)
def offers(rider_id: UUID, user: RiderUser, db: Database):
    check_rider(db, user, rider_id)

    return {"offers": list_offers(db, rider_id)}


@router.post(
    "/{rider_id}/offers/{offer_id}/accept",
    response_model=OrderResponse,
)
def accept(rider_id: UUID, offer_id: UUID, user: RiderUser, db: Database):
    check_rider(db, user, rider_id)

    try:
        order = accept_offer(db, rider_id, offer_id)

        db.commit()

    except RedisError:
        raise HTTPException(
            503,
            "Location service unavailable",
        )

    return order
