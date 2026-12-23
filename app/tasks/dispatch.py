from uuid import UUID

from app.celery_app import celery_app
from app.db.session import SessionLocal
from app.services.dispatch import dispatch_order
from app.services.dispatch_schedule import claim_due_intents


@celery_app.task(name="dispatch.scan")
def scan():
    # If publication fails, the five-second lease expires and a later scan retries.
    for order_id in claim_due_intents():
        dispatch_one.apply_async(args=[str(order_id)], retry=False)


@celery_app.task(name="dispatch.one")
def dispatch_one(order_id: str):
    # A fresh transaction per job; faults roll back and the periodic scan retries.
    with SessionLocal.begin() as db:
        offer_id = dispatch_order(db, UUID(order_id))
        return str(offer_id) if offer_id is not None else None
