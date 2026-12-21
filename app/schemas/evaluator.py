from uuid import UUID

from pydantic import BaseModel, Field, model_validator


class Coordinates(BaseModel):
    lat: float = Field(
        ge=-85.05112878,
        le=85.05112878,
    )

    lng: float = Field(ge=-180, le=180)


class CreateActorsRequest(BaseModel):
    riders: int = Field(ge=0, le=1000, strict=True)
    restaurants: int = Field(ge=0, le=1000, strict=True)
    customers: int = Field(ge=0, le=1000, strict=True)

    near: Coordinates

    rider_capacity: int = Field(
        default=2,
        ge=1,
        le=100,
        strict=True,
    )

    @model_validator(mode="after")
    def validate_total(self):
        if self.riders + self.restaurants + self.customers == 0:
            raise ValueError("At least one actor is required")

        return self


class ActorResponse(BaseModel):
    id: UUID
    token: str


class RiderActorResponse(ActorResponse):
    capacity: int


class CreateActorsResponse(BaseModel):
    riders: list[RiderActorResponse]
    restaurants: list[ActorResponse]
    customers: list[ActorResponse]
