"""Day 4 tracking, ETA, SSE and grounded-support regression tests.

PostgreSQL and Redis use the guarded test services from conftest.py.
Only the external LLM is simulated in the support integration tests.
"""
import asyncio
import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from time import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import httpx
import pytest
from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials
from fastapi.testclient import TestClient
from pydantic import SecretStr
from redis.exceptions import RedisError
from sqlalchemy import delete
from sqlalchemy.exc import SQLAlchemyError

from app.api import tracking as sse
from app.core.security import create_access_token
from app.db.redis import redis_client
from app.db.session import SessionLocal
from app.main import app
from app.models import Order, Restaurant, Rider, User
from app.services import support, tracking
from app.services.eta import estimate_eta, haversine_km, travel_minutes
from app.services.evaluator import RIDER_GEO_KEY, RIDER_HEARTBEAT_KEY


@pytest.fixture
def delivery():
    """Seed only test-owned rows and clean them even after a failed assertion."""
    owner, other, admin, rider, restaurant, order_id = [uuid4() for _ in range(6)]
    users = [owner, other, admin, rider, restaurant]
    roles = ["customer", "customer", "admin", "rider", "restaurant"]
    try:
        with SessionLocal.begin() as db:
            db.add_all(
                User(id=uid, name="Day 4 test", email=f"{uid}@example.invalid", role=role)
                for uid, role in zip(users, roles)
            )
            db.flush()
            db.add(Rider(user_id=rider, capacity=2, active_order_count=1))
            db.add(Restaurant(user_id=restaurant, latitude=28.48, longitude=77.18))
            db.flush()
            db.add(Order(
                id=order_id, customer_id=owner, restaurant_id=restaurant,
                rider_id=rider, idempotency_key=str(order_id), status="PICKED_UP",
                total=Decimal("500"), delivery_lat=28.50, delivery_lng=77.20,
                paid_at=datetime.now(UTC)-timedelta(hours=1),
                updated_at=datetime.now(UTC)-timedelta(minutes=50),
            ))
        with TestClient(app) as client:
            r = client.post(f"/api/riders/{rider}/location", headers=auth(rider),
                            json={"lat": 28.49, "lng": 77.19})
            assert r.status_code == 200, r.text
            yield SimpleNamespace(client=client, owner=owner, other=other, admin=admin,
                                  rider=rider, restaurant=restaurant, order_id=order_id)
    finally:
        with SessionLocal.begin() as db:
            db.execute(delete(Order).where(Order.id == order_id))
            db.execute(delete(Rider).where(Rider.user_id == rider))
            db.execute(delete(Restaurant).where(Restaurant.user_id == restaurant))
            db.execute(delete(User).where(User.id.in_(users)))
        redis_client.zrem(RIDER_GEO_KEY, str(rider))
        redis_client.zrem(RIDER_HEARTBEAT_KEY, str(rider))


def auth(uid):
    return {"Authorization": "Bearer " + create_access_token(uid)}


def credentials(uid):
    return HTTPAuthorizationCredentials(scheme="Bearer", credentials=create_access_token(uid))


def snapshot(d, actor="owner"):
    return tracking.get_tracking_snapshot(d.order_id, credentials(getattr(d, actor)))


def complete(d):
    r = d.client.post(f"/api/orders/{d.order_id}/status", headers=auth(d.rider),
                      json={"status": "DELIVERED"})
    assert r.status_code == 200, r.text


def event(text):
    lines = text.splitlines()
    assert lines[0].startswith("event: ")
    return lines[0][7:], json.loads(lines[1][6:])


def ask(d, actor="owner", question="Where is my order and why is it late?"):
    return d.client.post("/api/support/ask", headers=auth(getattr(d, actor)),
                         json={"order_id": str(d.order_id), "question": question})


def test_haversine_and_travel():
    assert haversine_km(0, 0, 0, 0) == 0
    assert haversine_km(0, 0, 0, 1) == pytest.approx(111.195, rel=0.001)
    assert haversine_km(28, 77, 29, 78) == pytest.approx(haversine_km(29, 78, 28, 77))
    assert travel_minutes(1) == 4


@pytest.mark.parametrize("status,expected", [
    ("PLACED", None), ("ACCEPTED", None), ("READY", 2),
    ("PICKED_UP", 0), ("DELIVERED", 0), ("CANCELLED", None),
])
def test_eta_by_status(status, expected):
    assert estimate_eta(status, (0, 0), (0, 0), (0, 0)) == expected


def test_eta_requires_coordinates():
    assert estimate_eta("PICKED_UP", None, (0, 0), (0, 0)) is None
    assert estimate_eta("PICKED_UP", (0, 0), (0, 0), None) is None
    assert estimate_eta("READY", (0, 0), None, (0, 0)) is None
    assert estimate_eta("READY", (0, 0), (0, .01), (0, .02)) > estimate_eta(
        "PICKED_UP", (0, .01), (0, .01), (0, .02))


@pytest.mark.parametrize("status,elapsed,paid,assigned,location,expected", [
    ("PLACED", 301, False, False, "NOT_ASSIGNED", "PAYMENT_PENDING"),
    ("PLACED", 299, False, False, "NOT_ASSIGNED", "NO_DELAY_DETERMINED"),
    ("PLACED", 301, True, False, "NOT_ASSIGNED", "RESTAURANT_ACCEPTANCE_PENDING"),
    ("ACCEPTED", 901, True, False, "NOT_ASSIGNED", "PREPARATION_TAKING_LONG"),
    ("READY", 121, True, False, "NOT_ASSIGNED", "AWAITING_RIDER"),
    ("READY", 601, True, True, "FRESH", "PICKUP_PENDING"),
    ("PICKED_UP", 2701, True, True, "FRESH", "DELIVERY_TAKING_LONG"),
    ("PICKED_UP", 2699, True, True, "FRESH", "NO_DELAY_DETERMINED"),
    ("PICKED_UP", 3000, True, True, "STALE", "RIDER_LOCATION_UNAVAILABLE"),
    ("DELIVERED", 3000, True, True, "NOT_APPLICABLE", "NOT_APPLICABLE"),
    ("CANCELLED", 3000, False, False, "NOT_APPLICABLE", "NOT_APPLICABLE"),
])
def test_delay_classification(status, elapsed, paid, assigned, location, expected):
    now = datetime.now(UTC)
    order = SimpleNamespace(status=status, updated_at=now-timedelta(seconds=elapsed),
                            paid_at=now if paid else None, rider_id=uuid4() if assigned else None)
    assert tracking.classify_delay(order, location) == expected


def test_real_fresh_snapshot(delivery):
    d = delivery
    data = snapshot(d)
    assert data["status"] == "PICKED_UP"
    assert data["rider_location_state"] == "FRESH"
    assert data["rider_location"]["lat"] == pytest.approx(28.49, abs=1e-5)
    assert data["rider_location"]["lng"] == pytest.approx(77.19, abs=1e-5)
    assert data["eta_minutes"] > 0
    assert data["delay_reason"] == "DELIVERY_TAKING_LONG"
    assert snapshot(d, "admin")["order_id"] == str(d.order_id)


@pytest.mark.parametrize("loss,expected", [
    ("heartbeat", "MISSING"), ("stale", "STALE"), ("geo", "MISSING"),
    ("redis_error", "UNAVAILABLE"),
])
def test_location_unavailable(delivery, monkeypatch, loss, expected):
    rid = str(delivery.rider)
    if loss == "heartbeat":
        redis_client.zrem(RIDER_HEARTBEAT_KEY, rid)
    elif loss == "stale":
        redis_client.zadd(RIDER_HEARTBEAT_KEY, {rid: time()-120})
    elif loss == "geo":
        redis_client.zrem(RIDER_GEO_KEY, rid)
    else:
        monkeypatch.setattr(tracking.redis_client, "pipeline", Mock(side_effect=RedisError("test outage")))
    data = snapshot(delivery)
    assert data["rider_location_state"] == expected
    assert data["rider_location"] is None
    assert data["eta_minutes"] is None
    assert data["delay_reason"] == "RIDER_LOCATION_UNAVAILABLE"


@pytest.mark.parametrize("actor,status", [(None, 401), ("other", 403), ("rider", 403), ("restaurant", 403)])
def test_tracking_http_permissions(delivery, actor, status):
    headers = auth(getattr(delivery, actor)) if actor else {}
    r = delivery.client.get(f"/api/orders/{delivery.order_id}/track", headers=headers)
    assert r.status_code == status, r.text


def test_tracking_missing_order(delivery):
    assert delivery.client.get(f"/api/orders/{uuid4()}/track", headers=auth(delivery.owner)).status_code == 404


@pytest.mark.parametrize("actor", ["owner", "admin"])
def test_terminal_http_stream(delivery, actor):
    complete(delivery)
    r = delivery.client.get(f"/api/orders/{delivery.order_id}/track",
                            headers=auth(getattr(delivery, actor)))
    assert r.status_code == 200, r.text
    assert r.headers["content-type"].startswith("text/event-stream")
    assert r.headers["x-accel-buffering"] == "no"
    assert "no-cache" in r.headers["cache-control"]
    frames = r.text.strip().split("\n\n")
    assert frames[0] == "retry: 2000"
    assert len(frames) == 2
    name, payload = event(frames[1])
    assert name == "snapshot"
    assert payload["status"] == "DELIVERED"
    assert payload["eta_minutes"] == 0
    assert payload["rider_location"] is None


def test_sse_updates_and_delivery_with_real_storage(delivery, monkeypatch):
    d = delivery
    monkeypatch.setattr(sse, "POLL_SECONDS", 0)

    async def run():
        request = SimpleNamespace(is_disconnected=AsyncMock(return_value=False))
        initial = snapshot(d)
        stream = sse.stream_tracking(request, d.order_id, credentials(d.owner), initial)
        try:
            assert await anext(stream) == "retry: 2000\n\n"
            assert event(await anext(stream)) == ("snapshot", initial)
            r = d.client.post(f"/api/riders/{d.rider}/location", headers=auth(d.rider),
                              json={"lat": 28.495, "lng": 77.195})
            assert r.status_code == 200, r.text
            name, payload = event(await asyncio.wait_for(anext(stream), 3))
            assert name == "update"
            assert payload["rider_location"]["lat"] == pytest.approx(28.495, abs=1e-5)
            complete(d)
            name, payload = event(await asyncio.wait_for(anext(stream), 3))
            assert name == "update" and payload["status"] == "DELIVERED"
            assert payload["rider_location"] is None
            with pytest.raises(StopAsyncIteration):
                await anext(stream)
        finally:
            await stream.aclose()
    asyncio.run(run())
    with SessionLocal() as db:
        assert db.get(Rider, d.rider).active_order_count == 0


def test_sse_heartbeat_and_disconnect(delivery, monkeypatch):
    monkeypatch.setattr(sse, "POLL_SECONDS", 0)
    monkeypatch.setattr(sse, "SSE_HEARTBEAT_SECONDS", 0)
    initial = snapshot(delivery)
    current = Mock(return_value=initial)
    monkeypatch.setattr(sse, "get_tracking_snapshot", current)

    async def run():
        request = SimpleNamespace(is_disconnected=AsyncMock(side_effect=[False, True]))
        stream = sse.stream_tracking(request, delivery.order_id, credentials(delivery.owner), initial)
        try:
            await anext(stream)
            await anext(stream)
            assert await asyncio.wait_for(anext(stream), 3) == ": heartbeat\n\n"
            with pytest.raises(StopAsyncIteration):
                await anext(stream)
        finally:
            await stream.aclose()
    asyncio.run(run())
    current.assert_called_once()


@pytest.mark.parametrize("error,code", [(HTTPException(403), 403), (SQLAlchemyError("test"), 503)])
def test_sse_error_closes_stream(delivery, monkeypatch, error, code):
    monkeypatch.setattr(sse, "POLL_SECONDS", 0)
    monkeypatch.setattr(sse, "get_tracking_snapshot", Mock(side_effect=error))
    initial = snapshot(delivery)

    async def run():
        request = SimpleNamespace(is_disconnected=AsyncMock(return_value=False))
        stream = sse.stream_tracking(request, delivery.order_id, credentials(delivery.owner), initial)
        try:
            await anext(stream)
            await anext(stream)
            assert event(await asyncio.wait_for(anext(stream), 3)) == ("tracking_error", {"code": code})
            with pytest.raises(StopAsyncIteration):
                await anext(stream)
        finally:
            await stream.aclose()
    asyncio.run(run())


def test_sse_rechecks_real_role(delivery, monkeypatch):
    monkeypatch.setattr(sse, "POLL_SECONDS", 0)
    initial = snapshot(delivery)
    token = credentials(delivery.owner)
    async def run():
        stream = sse.stream_tracking(
            SimpleNamespace(is_disconnected=AsyncMock(return_value=False)),
            delivery.order_id, token, initial)
        try:
            await anext(stream)
            await anext(stream)
            with SessionLocal.begin() as db:
                db.get(User, delivery.owner).role = "restaurant"
            assert event(await asyncio.wait_for(anext(stream), 3)) == ("tracking_error", {"code": 403})
            with pytest.raises(StopAsyncIteration):
                await anext(stream)
        finally:
            await stream.aclose()
    asyncio.run(run())


@pytest.fixture
def provider(monkeypatch):
    monkeypatch.setattr(support.settings, "llm_api_key", SecretStr("fake-test-key"))
    body = {"candidates": [{"content": {"parts": [{"functionCall": {
        "name": "get_order_context", "args": {"intent": "both"},
    }}]}}]}
    post = Mock(return_value=httpx.Response(
        200, json=body, request=httpx.Request("POST", "https://example.invalid")))
    monkeypatch.setattr(support.httpx, "post", post)
    return post


def test_real_support_combined(delivery, provider):
    r = ask(delivery)
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["source"] == "llm_tool"
    assert "28.49000, 77.19000" in data["answer"]
    assert "extended period" in data["answer"]
    assert data["eta_minutes"] == snapshot(delivery)["eta_minutes"]
    provider.assert_called_once()
    body = provider.call_args.kwargs["json"]
    assert str(delivery.order_id) not in str(body)


@pytest.mark.parametrize("actor", ["other", "admin", "rider", "restaurant"])
def test_real_support_permissions(delivery, provider, actor):
    assert ask(delivery, actor).status_code == 403
    provider.assert_not_called()


def test_real_support_fallback_stale(delivery, provider):
    provider.side_effect = httpx.ReadTimeout("simulated provider outage")
    redis_client.zadd(RIDER_HEARTBEAT_KEY, {str(delivery.rider): time()-120})
    r = ask(delivery)
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["source"] == "fallback"
    assert data["eta_minutes"] is None
    assert data["delay_reason"] == "RIDER_LOCATION_UNAVAILABLE"
    assert "exact cause of any delay cannot be determined" in data["answer"]


def test_real_support_refresh_after_provider(delivery, provider):
    result = provider.return_value
    def finish_during_call(*args, **kwargs):
        complete(delivery)
        return result
    provider.side_effect = finish_during_call
    r = ask(delivery)
    assert r.status_code == 200, r.text
    assert r.json()["order_status"] == "DELIVERED"
    assert r.json()["eta_minutes"] == 0
    assert "Latest rider coordinates" not in r.json()["answer"]
