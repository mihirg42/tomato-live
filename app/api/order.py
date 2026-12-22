from typing import Annotated
from uuid import UUID

from fastapi import (
    APIRouter,
    Depends,
    Header,
    Response,
)
from sqlalchemy.orm import Session

from app.core.security import get_current_user, require_roles
from app.db.session import get_db
from app.models import User, UserRole
from app.schemas.order import (
    CreateOrderRequest,
    OrderResponse,
    UpdateOrderStatusRequest,
)
from app.services.order import create_order, get_order, change_status

router = APIRouter(
    prefix="/api/orders",
    tags=["Orders"],
)


@router.post(
    "",
    response_model=OrderResponse,
    status_code=201,
)
def place_order(
    request: CreateOrderRequest,
    response: Response,
    customer: Annotated[
        User,
        Depends(require_roles(UserRole.CUSTOMER)),
    ],
    db: Annotated[Session, Depends(get_db)],
    key: Annotated[
        str,
        Header(
            alias="Idempotency-Key",
            min_length=1,
            max_length=128,
            pattern=r"^[!-~]+$",
        ),
    ],
):
    order, created = create_order(
        db,
        customer,
        key,
        request,
    )

    db.commit()

    if not created:
        response.status_code = 200

    return order


@router.get(
    "/{order_id}",
    response_model=OrderResponse,
)
def retrieve_order(
    order_id: UUID,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
):
    return get_order(db, user, order_id)


@router.post(
    "/{order_id}/status",
    response_model=OrderResponse,
)
def update_order_status(
    order_id: UUID,
    request: UpdateOrderStatusRequest,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
):
    order = change_status(
        db,
        user,
        order_id,
        request.status,
    )

    db.commit()

    return order
