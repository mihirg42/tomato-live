from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class OfferResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    offer_id: UUID = Field(validation_alias="id")
    order_id: UUID


class OfferList(BaseModel):
    offers: list[OfferResponse]
