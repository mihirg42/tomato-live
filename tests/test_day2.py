import hmac
import json

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from time import time
from uuid import UUID, uuid4

import pytest

from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import delete, select, func

from app.core.config import settings
from app.db.redis import redis_client
from app.db.session import SessionLocal
from app.main import app
from app.models import (
    DispatchIntent,
    Order,
    PaymentEvent,
    Restaurant,
    Rider,
    User,
)


@pytest.fixture
def context(monkeypatch):

    secret = "local-test-webhook-secret"

    monkeypatch.setattr(
        settings,
        "payment_webhook_secret",
        SecretStr(secret),
    )

    with TestClient(app) as client:

        response = client.post(
            "/api/eval/actors",
            json={
                "riders": 1,
                "restaurants": 2,
                "customers": 2,
                "near": {
                    "lat": 28.4089,
                    "lng": 77.3178,
                },
            },
        )

        assert response.status_code == 200
        actors = response.json()

        ids = [UUID(actor["id"]) for group in actors.values() for actor in group]

        try:
            yield client, actors, secret

        finally:
            with SessionLocal.begin() as db:

                order_ids = select(Order.id).where(Order.customer_id.in_(ids))

                db.execute(
                    delete(DispatchIntent).where(DispatchIntent.order_id.in_(order_ids))
                )

                db.execute(
                    delete(PaymentEvent).where(PaymentEvent.order_id.in_(order_ids))
                )

                db.execute(delete(Order).where(Order.customer_id.in_(ids)))

                db.execute(delete(Rider).where(Rider.user_id.in_(ids)))

                db.execute(delete(Restaurant).where(Restaurant.user_id.in_(ids)))

                db.execute(delete(User).where(User.id.in_(ids)))

            rider_ids = [actor["id"] for actor in actors["riders"]]

            redis_client.zrem(
                "riders:geo",
                *rider_ids,
            )

            redis_client.zrem(
                "riders:last_seen",
                *rider_ids,
            )


def auth(actor):
    return {"Authorization": f"Bearer {actor['token']}"}


def create_request(context, key=None):
    client, actors, _ = context

    headers = auth(actors["customers"][0])
    headers["Idempotency-Key"] = key or str(uuid4())

    payload = {
        "restaurant_id": (actors["restaurants"][0]["id"]),
        "total": 500,
    }

    return client.post(
        "/api/orders",
        headers=headers,
        json=payload,
    )


def signed_payment(
    order_id,
    secret,
    amount=500,
    event_id=None,
    timestamp=None,
):
    event = {
        "id": event_id or str(uuid4()),
        "type": "payment.succeeded",
        "data": {
            "order_id": order_id,
            "amount": amount,
        },
    }

    body = json.dumps(event).encode()

    if timestamp is None:
        timestamp = int(time())

    signature = hmac.new(
        secret.encode(),
        str(timestamp).encode() + b"." + body,
        "sha256",
    ).hexdigest()

    return body, {
        "Content-Type": "application/json",
        "X-Signature": (f"t={timestamp},v1={signature}"),
    }


def update_status(client, actor, order_id, status):
    return client.post(
        f"/api/orders/{order_id}/status",
        headers=auth(actor),
        json={"status": status},
    )


def test_order_creation(context):
    response = create_request(context)

    assert response.status_code == 201
    assert response.json()["status"] == "PLACED"
    assert response.json()["total"] == 500
    assert response.json()["rider_id"] is None


def test_idempotency(context):
    key = str(uuid4())

    first = create_request(context, key)
    second = create_request(context, key)

    assert first.status_code == 201
    assert second.status_code == 200
    assert first.json()["id"] == second.json()["id"]


def test_concurrent_idempotency(context):
    _, actors, _ = context

    headers = auth(actors["customers"][0])
    key = str(uuid4())
    headers["Idempotency-Key"] = key

    payload = {
        "restaurant_id": actors["restaurants"][0]["id"],
        "total": 500,
    }

    barrier = Barrier(4, timeout=10)

    def send():
        with TestClient(app) as client:
            barrier.wait()

            return client.post(
                "/api/orders",
                headers=headers,
                json=payload,
            )

    with ThreadPoolExecutor(max_workers=4) as executor:
        futures = [executor.submit(send) for _ in range(4)]

        results = [future.result() for future in futures]

    assert sorted(r.status_code for r in results) == [200, 200, 200, 201]

    assert len({r.json()["id"] for r in results}) == 1

    with SessionLocal() as db:
        count = db.scalar(
            select(func.count())
            .select_from(Order)
            .where(
                Order.customer_id == UUID(actors["customers"][0]["id"]),
                Order.idempotency_key == key,
            )
        )

    assert count == 1


def test_idempotency_payload_conflict(context):
    client, actors, _ = context

    key = str(uuid4())
    assert create_request(context, key).status_code == 201

    response = client.post(
        "/api/orders",
        headers={
            **auth(actors["customers"][0]),
            "Idempotency-Key": key,
        },
        json={
            "restaurant_id": (actors["restaurants"][0]["id"]),
            "total": 600,
        },
    )

    assert response.status_code == 409


def test_order_ownership(context):
    client, actors, _ = context

    order_id = create_request(context).json()["id"]

    response = client.get(
        f"/api/orders/{order_id}",
        headers=auth(actors["customers"][1]),
    )

    assert response.status_code == 403


def test_unpaid_order_cannot_be_accepted(context):
    client, actors, _ = context

    order_id = create_request(context).json()["id"]

    response = update_status(
        client,
        actors["restaurants"][0],
        order_id,
        "ACCEPTED",
    )

    assert response.status_code == 409


def test_cancel_unpaid_order(context):
    client, actors, _ = context

    order_id = create_request(context).json()["id"]

    response = update_status(
        client,
        actors["customers"][0],
        order_id,
        "CANCELLED",
    )

    assert response.status_code == 200
    assert response.json()["status"] == "CANCELLED"


def test_illegal_transition(context):
    client, actors, _ = context

    order_id = create_request(context).json()["id"]

    response = update_status(
        client,
        actors["restaurants"][0],
        order_id,
        "READY",
    )

    assert response.status_code == 409


def test_payment_and_ready(context):
    client, actors, secret = context

    order_id = create_request(context).json()["id"]

    body, headers = signed_payment(
        order_id,
        secret,
    )

    first = client.post(
        "/api/payments/webhook",
        content=body,
        headers=headers,
    )

    repeat = client.post(
        "/api/payments/webhook",
        content=body,
        headers=headers,
    )

    assert first.status_code == 200
    assert first.json()["status"] == "processed"

    assert repeat.status_code == 200
    assert repeat.json()["status"] == "already_processed"

    accepted = update_status(
        client,
        actors["restaurants"][0],
        order_id,
        "ACCEPTED",
    )

    assert accepted.status_code == 200

    ready = update_status(
        client,
        actors["restaurants"][0],
        order_id,
        "READY",
    )

    assert ready.status_code == 200

    with SessionLocal() as db:
        assert (
            db.get(
                DispatchIntent,
                UUID(order_id),
            )
            is not None
        )

        count = db.scalar(
            select(func.count())
            .select_from(PaymentEvent)
            .where(PaymentEvent.order_id == UUID(order_id))
        )

        assert count == 1


def test_forged_payment(context):
    client, _, _ = context

    order_id = create_request(context).json()["id"]

    body, headers = signed_payment(
        order_id,
        "incorrect-secret",
    )

    response = client.post(
        "/api/payments/webhook",
        content=body,
        headers=headers,
    )

    assert response.status_code == 401


@pytest.mark.parametrize("offset", [-600, 600])
def test_invalid_payment_timestamp(context, offset):
    client, _, secret = context

    order_id = create_request(context).json()["id"]

    body, headers = signed_payment(
        order_id,
        secret,
        timestamp=int(time()) + offset,
    )

    response = client.post(
        "/api/payments/webhook",
        content=body,
        headers=headers,
    )

    assert response.status_code == 401


def test_payment_amount_mismatch(context):
    client, _, secret = context

    order_id = create_request(context).json()["id"]

    body, headers = signed_payment(
        order_id,
        secret,
        amount=999,
    )

    response = client.post(
        "/api/payments/webhook",
        content=body,
        headers=headers,
    )

    assert response.status_code == 409


def test_concurrent_payment(context):
    _, _, secret = context

    order_id = create_request(context).json()["id"]
    body, headers = signed_payment(order_id, secret)

    barrier = Barrier(2, timeout=10)

    def send():
        with TestClient(app) as client:
            barrier.wait()

            return client.post(
                "/api/payments/webhook",
                content=body,
                headers=headers,
            )

    with ThreadPoolExecutor(max_workers=2) as executor:
        a = executor.submit(send)
        b = executor.submit(send)

        results = [a.result(), b.result()]

    assert all(result.status_code == 200 for result in results)

    assert {result.json()["status"] for result in results} == {
        "processed",
        "already_processed",
    }

    with SessionLocal() as db:
        count = db.scalar(
            select(func.count())
            .select_from(PaymentEvent)
            .where(PaymentEvent.order_id == UUID(order_id))
        )

    assert count == 1


def _assert_payment_state(order_id, paid, event_count):
    """Check durable side effects, not just the HTTP response."""
    with SessionLocal() as db:
        order = db.get(Order, UUID(order_id))
        assert (order.paid_at is not None) == paid
        count = db.scalar(
            select(func.count())
            .select_from(PaymentEvent)
            .where(PaymentEvent.order_id == UUID(order_id))
        )
        assert count == event_count


def _concurrent_requests(*requests):
    """Start competing requests on independent HTTP clients."""
    barrier = Barrier(len(requests), timeout=10)

    def send(request):
        with TestClient(app) as client:
            barrier.wait()
            return request(client)

    with ThreadPoolExecutor(max_workers=len(requests)) as executor:
        futures = [executor.submit(send, request) for request in requests]
        return [future.result(timeout=30) for future in futures]


def _pay(client, body, headers):
    return client.post(
        "/api/payments/webhook", content=body, headers=headers
    )


def test_missing_idempotency_key(context):
    client, actors, _ = context
    response = client.post(
        "/api/orders",
        headers=auth(actors["customers"][0]),
        json={"restaurant_id": actors["restaurants"][0]["id"], "total": 500},
    )
    assert response.status_code == 422


@pytest.mark.parametrize("total", [0, -1, "1.001", "10000000000"])
def test_invalid_total(context, total):
    client, actors, _ = context
    response = client.post(
        "/api/orders",
        headers={
            **auth(actors["customers"][0]),
            "Idempotency-Key": str(uuid4()),
        },
        json={"restaurant_id": actors["restaurants"][0]["id"], "total": total},
    )
    assert response.status_code == 422


def test_order_requires_authentication(context):
    client, actors, _ = context
    response = client.post(
        "/api/orders",
        headers={"Idempotency-Key": str(uuid4())},
        json={"restaurant_id": actors["restaurants"][0]["id"], "total": 500},
    )
    assert response.status_code == 401
    order_id = create_request(context).json()["id"]
    assert client.get(f"/api/orders/{order_id}").status_code == 401
    assert client.post(
        f"/api/orders/{order_id}/status", json={"status": "CANCELLED"}
    ).status_code == 401


def test_other_restaurant_cannot_access_order(context):
    client, actors, _ = context
    order_id = create_request(context).json()["id"]
    assert client.get(
        f"/api/orders/{order_id}",
        headers=auth(actors["restaurants"][1]),
    ).status_code == 403
    assert update_status(
        client, actors["restaurants"][1], order_id, "ACCEPTED"
    ).status_code == 403


def test_distinct_customers_may_reuse_key(context):
    client, actors, _ = context
    key = str(uuid4())
    first = create_request(context, key)
    second = client.post(
        "/api/orders",
        headers={**auth(actors["customers"][1]), "Idempotency-Key": key},
        json={"restaurant_id": actors["restaurants"][0]["id"], "total": 500},
    )
    assert first.status_code == second.status_code == 201
    assert first.json()["id"] != second.json()["id"]


def test_tampered_payment_body(context):
    client, _, secret = context
    order_id = create_request(context).json()["id"]
    body, headers = signed_payment(order_id, secret)
    # Even semantically equivalent JSON with changed whitespace is invalid.
    response = _pay(client, body + b" ", headers)
    assert response.status_code == 401
    _assert_payment_state(order_id, paid=False, event_count=0)


def test_payment_for_nonexistent_order(context):
    client, _, secret = context
    order_id = str(uuid4())
    body, headers = signed_payment(order_id, secret)
    assert _pay(client, body, headers).status_code == 404
    with SessionLocal() as db:
        assert db.get(PaymentEvent, json.loads(body)["id"]) is None


def test_payment_for_cancelled_order(context):
    client, actors, secret = context
    order_id = create_request(context).json()["id"]
    assert update_status(
        client, actors["customers"][0], order_id, "CANCELLED"
    ).status_code == 200
    body, headers = signed_payment(order_id, secret)
    assert _pay(client, body, headers).status_code == 409
    _assert_payment_state(order_id, paid=False, event_count=0)


def test_different_event_for_paid_order(context):
    client, _, secret = context
    order_id = create_request(context).json()["id"]
    body, headers = signed_payment(order_id, secret)
    assert _pay(client, body, headers).json()["status"] == "processed"
    with SessionLocal() as db:
        first_paid_at = db.get(Order, UUID(order_id)).paid_at

    next_body, next_headers = signed_payment(order_id, secret)
    assert _pay(client, next_body, next_headers).status_code == 409
    _assert_payment_state(order_id, paid=True, event_count=1)
    with SessionLocal() as db:
        assert db.get(Order, UUID(order_id)).paid_at == first_paid_at


def test_concurrent_payment_and_cancellation(context):
    _, actors, secret = context
    order_id = create_request(context).json()["id"]
    body, headers = signed_payment(order_id, secret)
    payment, cancellation = _concurrent_requests(
        lambda client: _pay(client, body, headers),
        lambda client: update_status(
            client, actors["customers"][0], order_id, "CANCELLED"
        ),
    )
    assert sorted([payment.status_code, cancellation.status_code]) == [200, 409]
    with SessionLocal() as db:
        order = db.get(Order, UUID(order_id))
        if payment.status_code == 200:
            assert order.status == "PLACED"
            assert order.paid_at is not None
        else:
            assert order.status == "CANCELLED"
            assert order.paid_at is None
    _assert_payment_state(
        order_id, paid=payment.status_code == 200,
        event_count=int(payment.status_code == 200),
    )


def test_concurrent_ready_transitions(context):
    client, actors, secret = context
    order_id = create_request(context).json()["id"]
    body, headers = signed_payment(order_id, secret)
    assert _pay(client, body, headers).status_code == 200
    restaurant = actors["restaurants"][0]
    assert update_status(client, restaurant, order_id, "ACCEPTED").status_code == 200

    results = _concurrent_requests(
        lambda client: update_status(client, restaurant, order_id, "READY"),
        lambda client: update_status(client, restaurant, order_id, "READY"),
    )
    assert sorted(r.status_code for r in results) == [200, 409]
    with SessionLocal() as db:
        assert db.get(Order, UUID(order_id)).status == "READY"
        count = db.scalar(
            select(func.count())
            .select_from(DispatchIntent)
            .where(DispatchIntent.order_id == UUID(order_id))
        )
        assert count == 1


def test_concurrent_different_events_for_same_order(context):
    _, _, secret = context
    order_id = create_request(context).json()["id"]
    a, ah = signed_payment(order_id, secret)
    b, bh = signed_payment(order_id, secret)
    results = _concurrent_requests(
        lambda client: _pay(client, a, ah),
        lambda client: _pay(client, b, bh),
    )
    assert sorted(r.status_code for r in results) == [200, 409]
    _assert_payment_state(order_id, paid=True, event_count=1)


def test_concurrent_event_id_reuse_across_orders(context):
    _, _, secret = context
    order_a = create_request(context).json()["id"]
    order_b = create_request(context).json()["id"]
    event_id = str(uuid4())
    a, ah = signed_payment(order_a, secret, event_id=event_id)
    b, bh = signed_payment(order_b, secret, event_id=event_id)
    results = _concurrent_requests(
        lambda client: _pay(client, a, ah),
        lambda client: _pay(client, b, bh),
    )
    assert sorted(r.status_code for r in results) == [200, 409]
    for order_id, response in zip((order_a, order_b), results):
        _assert_payment_state(
            order_id, paid=response.status_code == 200,
            event_count=int(response.status_code == 200),
        )
