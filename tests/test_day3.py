from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from threading import Barrier
from time import time
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select, func

from app.db.redis import redis_client
from app.db.session import SessionLocal
from app.main import app
from app.models import DispatchIntent, DispatchOffer, Order, Restaurant, Rider, User
from app.services.dispatch import dispatch_order
from app.services.location import nearby_riders


def auth(actor):
    return {"Authorization": "Bearer " + actor["token"]}


@pytest.fixture
def actors():
    # Use an isolated area away from the Day 1/2 fixtures.
    with TestClient(app) as client:
        r = client.post("/api/eval/actors", json={
            "riders": 2, "restaurants": 1, "customers": 1,
            "near": {"lat": 41.1234, "lng": 19.1234}, "rider_capacity": 1,
        })
        assert r.status_code == 200
        data = r.json()
        ids = [UUID(a["id"]) for group in data.values() for a in group]
        # First rider closer than second, no distance tie.
        for i, rider in enumerate(data["riders"]):
            r = client.post(f"/api/riders/{rider['id']}/location", headers=auth(rider),
                            json={"lat": 41.1234 + i * .01, "lng": 19.1234})
            assert r.status_code == 200
        try:
            yield client, data
        finally:
            with SessionLocal.begin() as db:
                order_ids = select(Order.id).where(Order.customer_id.in_(ids))
                for model in (DispatchOffer, DispatchIntent):
                    db.execute(delete(model).where(model.order_id.in_(order_ids)))
                db.execute(delete(Order).where(Order.customer_id.in_(ids)))
                db.execute(delete(Rider).where(Rider.user_id.in_(ids)))
                db.execute(delete(Restaurant).where(Restaurant.user_id.in_(ids)))
                db.execute(delete(User).where(User.id.in_(ids)))
            rider_ids = [a["id"] for a in data["riders"]]
            redis_client.zrem("riders:geo", *rider_ids)
            redis_client.zrem("riders:last_seen", *rider_ids)


def create_ready(data):
    oid = uuid4()
    with SessionLocal.begin() as db:
        db.add(Order(id=oid, customer_id=UUID(data["customers"][0]["id"]),
                     restaurant_id=UUID(data["restaurants"][0]["id"]),
                     idempotency_key=str(uuid4()), total=Decimal("500"),
                     status="READY", paid_at=datetime.now(UTC)))
        db.flush()
        db.add(DispatchIntent(order_id=oid))
    return oid


def process(oid):
    with SessionLocal.begin() as db:
        return dispatch_order(db, oid)


def offered(oid):
    with SessionLocal() as db:
        return db.scalar(select(DispatchOffer).where(
            DispatchOffer.order_id == oid, DispatchOffer.status == "PENDING"))


def accept(client, actor, oid):
    return client.post(f"/api/riders/{actor['id']}/offers/{oid}/accept", headers=auth(actor))


def test_location_permissions_and_validation(actors):
    client, data = actors
    a, b = data["riders"]
    path = f"/api/riders/{a['id']}/location"
    assert client.post(path, json={"lat": 0, "lng": 0}).status_code == 401
    assert client.post(path, headers=auth(b), json={"lat": 0, "lng": 0}).status_code == 403
    assert client.post(path, headers=auth(a), json={"lat": 90, "lng": 0}).status_code == 422


def test_nearest_online(actors):
    _, data = actors
    a, b = data["riders"]
    result = nearby_riders(41.1234, 19.1234)
    assert result.index(UUID(a["id"])) < result.index(UUID(b["id"]))
    redis_client.zadd("riders:last_seen", {a["id"]: time() - 61})
    assert UUID(a["id"]) not in nearby_riders(41.1234, 19.1234)


def test_offer_accept_and_delivery(actors):
    client, data = actors
    a, b = data["riders"]
    oid = create_ready(data)
    offer_id = process(oid)
    assert offered(oid).rider_id == UUID(a["id"])
    assert process(oid) is None
    response = client.get(f"/api/riders/{a['id']}/offers", headers=auth(a))
    assert {"offer_id": str(offer_id), "order_id": str(oid)} in response.json()["offers"]
    assert client.get(f"/api/riders/{a['id']}/offers", headers=auth(b)).status_code == 403
    assert accept(client, b, offer_id).status_code == 403
    assert accept(client, a, offer_id).status_code == 200
    assert accept(client, a, offer_id).status_code == 200
    with SessionLocal() as db:
        assert db.get(Order, oid).rider_id == UUID(a["id"])
        assert db.get(Rider, UUID(a["id"])).active_order_count == 1
    for status in ("PICKED_UP", "DELIVERED"):
        assert client.post(f"/api/orders/{oid}/status", headers=auth(a),
                           json={"status": status}).status_code == 200
    with SessionLocal() as db:
        assert db.get(Rider, UUID(a["id"])).active_order_count == 0


def test_expiry_and_next_candidate(actors):
    client, data = actors
    a, b = data["riders"]
    oid = create_ready(data)
    old_id = process(oid)
    with SessionLocal.begin() as db:
        db.get(DispatchOffer, old_id).expires_at = datetime.now(UTC) - timedelta(seconds=1)
        db.get(DispatchIntent, oid).next_attempt_at = datetime.now(UTC) - timedelta(seconds=1)
    assert accept(client, a, old_id).status_code == 409
    new_id = process(oid)
    assert new_id != old_id
    assert offered(oid).rider_id == UUID(b["id"])
    assert accept(client, a, old_id).status_code == 409
    assert accept(client, b, new_id).status_code == 200


def test_duplicate_jobs(actors):
    _, data = actors
    oid = create_ready(data)
    barrier = Barrier(4)
    def run(_):
        barrier.wait(timeout=10)
        return process(oid)
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(run, range(4)))
    assert sum(result is not None for result in results) == 1
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(DispatchOffer)
                         .where(DispatchOffer.order_id == oid)) == 1


def test_concurrent_duplicate_acceptance(actors):
    client, data = actors
    a = data["riders"][0]
    oid = create_ready(data)
    offer_id = process(oid)
    barrier = Barrier(2)
    def run(_):
        barrier.wait(timeout=10)
        return accept(client, a, offer_id).status_code
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert list(pool.map(run, range(2))) == [200, 200]
    with SessionLocal() as db:
        assert db.get(Rider, UUID(a["id"])).active_order_count == 1


def test_simultaneous_orders_reserve_capacity(actors):
    _, data = actors
    ids = [create_ready(data) for _ in range(4)]
    barrier = Barrier(4)
    def run(oid):
        barrier.wait(timeout=10)
        return process(oid)
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(run, ids))
    # SKIP LOCKED may temporarily leave an order unoffered; later scans recover.
    with SessionLocal() as db:
        counts = db.execute(select(DispatchOffer.rider_id, func.count())
            .where(DispatchOffer.order_id.in_(ids), DispatchOffer.status == "PENDING")
            .group_by(DispatchOffer.rider_id)).all()
        assert counts
        assert all(count <= 1 for _, count in counts)


def test_no_eligible_rider_recovers(actors):
    _, data = actors
    for a in data["riders"]:
        redis_client.zadd("riders:last_seen", {a["id"]: time() - 61})
    oid = create_ready(data)
    assert process(oid) is None
    with SessionLocal.begin() as db:
        intent = db.get(DispatchIntent, oid)
        assert intent.next_attempt_at > datetime.now(UTC)
        intent.next_attempt_at = datetime.now(UTC) - timedelta(seconds=1)
    redis_client.zadd("riders:last_seen", {data["riders"][0]["id"]: time()})
    assert process(oid) is not None


def test_durable_publication_lease_recovers(actors):
    from app.services.dispatch_schedule import claim_due_intents

    _, data = actors
    oid = create_ready(data)
    assert oid in claim_due_intents()
    # Simulate publisher dying before broker delivery.
    assert oid not in claim_due_intents()
    with SessionLocal.begin() as db:
        db.get(DispatchIntent, oid).published_at = datetime.now(UTC) - timedelta(seconds=6)
    assert oid in claim_due_intents()
    # The rediscovered job can run and duplicates cannot create another offer.
    assert process(oid) is not None
    assert process(oid) is None
    assert oid not in claim_due_intents()


def test_capacity_backstop_concurrent_acceptance(actors):
    client, data = actors
    rider = data["riders"][0]
    ids = [create_ready(data), create_ready(data)]
    # Simulate a prior inconsistent reservation state to independently test
    # the acceptance backstop. This deliberately bypasses normal selection.
    offers = [uuid4(), uuid4()]
    with SessionLocal.begin() as db:
        for order_id, offer_id in zip(ids, offers):
            db.add(DispatchOffer(id=offer_id, order_id=order_id,
                rider_id=UUID(rider["id"]),
                expires_at=datetime.now(UTC)+timedelta(seconds=30)))
    barrier = Barrier(2)
    def run(offer_id):
        barrier.wait(timeout=10)
        return accept(client, rider, offer_id).status_code
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(run, offers)) == [200, 409]
    with SessionLocal() as db:
        assert db.get(Rider, UUID(rider["id"])).active_order_count == 1
        assert sum(db.get(Order, oid).rider_id is not None for oid in ids) == 1
