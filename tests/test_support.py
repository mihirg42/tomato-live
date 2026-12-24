"""Run from the repository with PYTHONPATH=. python -m pytest -q /path/to/this/file.
No real provider, PostgreSQL or Redis requests are made by this suite.
"""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.core.security import create_access_token
from app.main import app
from app.models import Order, Restaurant, User, UserRole
from app.services import support, tracking


def response(data=None, status=200):
    return httpx.Response(
        status,
        json=data or {},
        request=httpx.Request("POST", "https://example.invalid"),
    )


def call(intent="tracking", name="get_order_context", args=None):
    return {
        "functionCall": {
            "name": name,
            "args": {"intent": intent} if args is None else args,
        }
    }


def result(*parts):
    return {"candidates": [{"content": {"parts": list(parts)}}]}


@pytest.fixture
def provider(monkeypatch):
    monkeypatch.setattr(support.settings, "llm_api_key", SecretStr("isolated-test-key"))
    post = Mock(return_value=response(result(call())))
    monkeypatch.setattr(support.httpx, "post", post)
    monkeypatch.setattr(support.time, "sleep", Mock())
    monkeypatch.setattr(support.random, "uniform", lambda a, b: 0)
    return post


@pytest.fixture
def world(monkeypatch, provider):
    owner, other, admin, rider, restaurant = [
        SimpleNamespace(id=uuid4(), role=role)
        for role in (
            UserRole.CUSTOMER,
            UserRole.CUSTOMER,
            UserRole.ADMIN,
            UserRole.RIDER,
            UserRole.RESTAURANT,
        )
    ]
    order = SimpleNamespace(
        id=uuid4(),
        customer_id=owner.id,
        restaurant_id=restaurant.id,
        rider_id=rider.id,
        status="PICKED_UP",
        delivery_lat=28.5,
        delivery_lng=77.2,
        updated_at=datetime.now(UTC) - timedelta(minutes=50),
        paid_at=datetime.now(UTC),
    )
    records = {(User, u.id): u for u in (owner, other, admin, rider, restaurant)}
    records.update(
        {
            (Order, order.id): order,
            (Restaurant, restaurant.id): SimpleNamespace(
                latitude=28.48, longitude=77.18
            ),
        }
    )
    session = Mock()
    session.get.side_effect = lambda cls, pk: records.get((cls, pk))
    session.__enter__ = Mock(return_value=session)
    session.__exit__ = Mock(return_value=False)
    monkeypatch.setattr(tracking, "SessionLocal", lambda: session)
    monkeypatch.setattr(
        tracking,
        "read_rider_location",
        lambda rid: ({"lat": 28.49, "lng": 77.19}, "FRESH"),
    )
    with TestClient(app) as client:
        yield SimpleNamespace(
            client=client,
            order=order,
            provider=provider,
            owner=owner,
            other=other,
            admin=admin,
            rider=rider,
            restaurant=restaurant,
        )


def ask(world, actor="owner", question="Where is my order?", order_id=None, token=None):
    headers = {}
    if actor is not None:
        headers["Authorization"] = "Bearer " + (
            token or create_access_token(getattr(world, actor).id)
        )
    return world.client.post(
        "/api/support/ask",
        headers=headers,
        json={"order_id": str(order_id or world.order.id), "question": question},
    )


@pytest.mark.parametrize("intent", ["tracking", "delay", "both"])
def test_tool_contract(provider, intent):
    provider.return_value = response(result(call(intent)))
    assert support.request_tool_call("test question") == intent
    args, kwargs = provider.call_args
    assert args[0].endswith(":generateContent")
    assert kwargs["headers"]["x-goog-api-key"] == "isolated-test-key"
    body = kwargs["json"]
    assert body["contents"][0]["parts"][0]["text"] == "test question"
    assert body["tools"][0]["functionDeclarations"] == [support.ORDER_TOOL]
    assert set(support.ORDER_TOOL["parameters"]["properties"]["intent"]["enum"]) == {
        "tracking", "delay", "both",
    }


def test_tracking_api(world):
    r = ask(world)
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["source"] == "llm_tool"
    assert data["order_status"] == "PICKED_UP"
    assert data["eta_minutes"] > 0
    assert "28.49000, 77.19000" in data["answer"]
    assert str(data["eta_minutes"]) in data["answer"]
    payload = str(world.provider.call_args.kwargs["json"])
    assert str(world.order.id) not in payload
    assert "28.49000" not in payload


def test_delay_api(world):
    world.provider.return_value = response(result(call("delay")))
    r = ask(world, question="Why is my order late?")
    assert r.status_code == 200, r.text
    assert r.json()["source"] == "llm_tool"
    assert r.json()["delay_reason"] == "DELIVERY_TAKING_LONG"
    assert "extended period" in r.json()["answer"]


def test_combined_intent_api(world):
    world.provider.return_value = response(result(call("both")))
    r = ask(world, question="Where is my order and why is it late?")
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["source"] == "llm_tool"
    assert data["order_status"] == "PICKED_UP"
    assert data["eta_minutes"] > 0
    assert "28.49000, 77.19000" in data["answer"]
    assert "extended period" in data["answer"]
    assert data["answer"].count("Estimated arrival") == 1
    world.provider.assert_called_once()


@pytest.mark.parametrize(
    "question,show_location,show_delay",
    [
        ("Where is my order?", True, False),
        ("Why is my order late?", False, True),
        ("Where is my order and why is it late?", True, True),
        ("What is the ETA and why is it delayed?", True, True),
    ],
)
def test_fallback_intents(world, question, show_location, show_delay):
    world.provider.side_effect = httpx.ReadTimeout("test timeout")
    r = ask(world, question=question)
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["source"] == "fallback"
    assert ("28.49000, 77.19000" in data["answer"]) == show_location
    assert ("extended period" in data["answer"]) == show_delay


def test_combined_intent_stale_location(world, monkeypatch):
    world.provider.return_value = response(result(call("both")))
    monkeypatch.setattr(tracking, "read_rider_location", lambda rid: (None, "STALE"))
    r = ask(world, question="Where is my order and why is it late?")
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["source"] == "llm_tool"
    assert data["eta_minutes"] is None
    assert data["delay_reason"] == "RIDER_LOCATION_UNAVAILABLE"
    assert "Fresh rider location is unavailable" in data["answer"]
    assert "exact cause of any delay cannot be determined" in data["answer"]


@pytest.mark.parametrize(
    "actor,status",
    [(None, 401), ("other", 403), ("admin", 403), ("rider", 403), ("restaurant", 403)],
)
def test_permissions_before_provider(world, actor, status):
    r = ask(world, actor=actor)
    assert r.status_code == status, r.text
    world.provider.assert_not_called()


def test_invalid_jwt(world):
    assert ask(world, token="invalid").status_code == 401
    world.provider.assert_not_called()


def test_missing_order(world):
    assert ask(world, order_id=uuid4()).status_code == 404
    world.provider.assert_not_called()


@pytest.mark.parametrize("question", ["", "ab", "x" * 1001])
def test_question_validation(world, question):
    assert ask(world, question=question).status_code == 422
    world.provider.assert_not_called()


@pytest.mark.parametrize(
    "data",
    [
        {},
        result({"text": "invented answer"}),
        result(call(), call("delay")),
        result(call(name="unknown_tool")),
        result(call(args={"intent": "refund"})),
        result(call(args={"intent": "tracking", "order_id": "other"})),
        result(call(args={})),
        result(call(args=["tracking"])),
    ],
)
def test_malformed_tool_fallback(world, data):
    world.provider.return_value = response(data)
    r = ask(world)
    assert r.status_code == 200, r.text
    assert r.json()["source"] == "fallback"
    assert r.json()["order_status"] == "PICKED_UP"


def test_transient_recovery(world):
    world.provider.side_effect = [
        response(status=503),
        response(status=502),
        response(result(call())),
    ]
    assert ask(world).json()["source"] == "llm_tool"
    assert world.provider.call_count == 3
    assert [c.args[0] for c in support.time.sleep.call_args_list] == [1, 2]


def test_persistent_unavailability(world):
    world.provider.return_value = response(status=503)
    r = ask(world, question="Why is my order late?")
    assert r.status_code == 200, r.text
    assert r.json()["source"] == "fallback"
    assert r.json()["delay_reason"] == "DELIVERY_TAKING_LONG"
    assert "extended period" in r.json()["answer"]
    assert world.provider.call_count == 3
    assert support.time.sleep.call_count == 2


@pytest.mark.parametrize("status", [400, 403, 429])
def test_nonretryable_response(world, status):
    world.provider.return_value = response(status=status)
    assert ask(world).json()["source"] == "fallback"
    assert world.provider.call_count == 1


def test_timeout(world):
    world.provider.side_effect = httpx.ReadTimeout("test timeout")
    assert ask(world).json()["source"] == "fallback"


def test_missing_key(world, monkeypatch):
    monkeypatch.setattr(support.settings, "llm_api_key", None)
    assert ask(world).json()["source"] == "fallback"
    world.provider.assert_not_called()


def test_terminal_status(world):
    world.order.status = "DELIVERED"
    r = ask(world).json()
    assert r["eta_minutes"] == 0
    assert r["delay_reason"] == "NOT_APPLICABLE"
    assert "delivered" in r["answer"]
    assert "Estimated arrival" not in r["answer"]


def test_stale_location(world, monkeypatch):
    monkeypatch.setattr(tracking, "read_rider_location", lambda rid: (None, "STALE"))
    r = ask(world).json()
    assert r["eta_minutes"] is None
    assert r["delay_reason"] == "RIDER_LOCATION_UNAVAILABLE"
    assert "Fresh rider location is unavailable" in r["answer"]


def test_refresh_after_provider(world):
    def update(*args, **kwargs):
        world.order.status = "DELIVERED"
        return response(result(call()))

    world.provider.side_effect = update
    assert ask(world).json()["order_status"] == "DELIVERED"


def test_recheck_authorization_after_provider(world):
    def update(*args, **kwargs):
        world.owner.role = UserRole.ADMIN
        return response(result(call()))

    world.provider.side_effect = update
    assert ask(world).status_code == 403
