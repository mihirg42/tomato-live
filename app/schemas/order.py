from datetime import datetime
from decimal import Decimal
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_serializer,
    model_validator,
)

from app.models.order import OrderStatus


class CreateOrderRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    restaurant_id: UUID

    total: Decimal = Field(
        gt=0,
        max_digits=12,
        decimal_places=2,
    )

    delivery_lat: float | None = Field(
        default=None,
        ge=-90,
        le=90,
    )

    delivery_lng: float | None = Field(
        default=None,
        ge=-180,
        le=180,
    )

    @model_validator(mode="after")
    def validate_coordinates(self):
        if (self.delivery_lat is None) != (self.delivery_lng is None):
            raise ValueError("Supply both delivery coordinates or neither")

        return self


class UpdateOrderStatusRequest(BaseModel):
    status: OrderStatus


class OrderResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    customer_id: UUID
    restaurant_id: UUID
    rider_id: UUID | None

    status: OrderStatus
    total: Decimal

    delivery_lat: float | None
    delivery_lng: float | None

    paid_at: datetime | None
    created_at: datetime
    updated_at: datetime

    @field_serializer("total")
    def serialize_total(self, value: Decimal):
        return float(value)
