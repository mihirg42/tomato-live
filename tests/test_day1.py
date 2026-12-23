from datetime import UTC, datetime, timedelta
from uuid import uuid4

import jwt
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from redis.exceptions import RedisError
from sqlalchemy import delete

from app.core.config import settings
from app.core.security import (
    ALGORITHM,
    ISSUER,
    create_access_token,
    hash_password,
    require_owner_or_admin,
    require_roles,
    verify_password,
)
from app.db.redis import redis_client
from app.db.session import SessionLocal
from app.main import app
from app.models import Restaurant, Rider, User, UserRole
from app.services import evaluator


@pytest.fixture(autouse=True)
def created_ids(monkeypatch):
    """Delete only actors created by this test, never flush a whole database."""
    ids = []

    def tracked_uuid():
        user_id = uuid4()
        ids.append(user_id)
        return user_id

    monkeypatch.setattr(evaluator, "uuid4", tracked_uuid)
    try:
        yield ids
    finally:
        if ids:
            try:
                with SessionLocal.begin() as db:
                    db.execute(delete(Rider).where(Rider.user_id.in_(ids)))
                    db.execute(delete(Restaurant).where(Restaurant.user_id.in_(ids)))
                    db.execute(delete(User).where(User.id.in_(ids)))
            finally:
                members = [str(user_id) for user_id in ids]
                with redis_client.pipeline(transaction=True) as pipeline:
                    pipeline.zrem(evaluator.RIDER_GEO_KEY, *members)
                    pipeline.zrem(evaluator.RIDER_HEARTBEAT_KEY, *members)
                    pipeline.execute()


@pytest.fixture
def registered_user(created_ids):
    user_id = uuid4()
    created_ids.append(user_id)
    email = f"{user_id}@example.com"
    password = "test-password-123"
    with SessionLocal.begin() as db:
        db.add(
            User(
                id=user_id,
                name="Test Customer",
                email=email,
                password_hash=hash_password(password),
                role=UserRole.CUSTOMER.value,
            )
        )
    return user_id, email, password


@pytest.fixture
def client():
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def actor_payload():
    return {
        "riders": 2,
        "restaurants": 1,
        "customers": 1,
        "near": {
            "lat": 28.4089,
            "lng": 77.3178,
        },
        "rider_capacity": 2,
    }


def test_health(client):
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_readiness(client, monkeypatch):
    monkeypatch.setattr("app.main.check_celery_ready", lambda: True)
    response = client.get("/ready")

    assert response.status_code == 200
    assert response.json()["database"] == "ok"
    assert response.json()["redis"] == "ok"
    assert response.json()["celery"] == "ok"


def test_readiness_without_celery_worker(client, monkeypatch):
    monkeypatch.setattr("app.main.check_celery_ready", lambda: False)
    assert client.get("/ready").status_code == 503
    assert client.get("/health").status_code == 200


def test_readiness_celery_broker_failure(client, monkeypatch):
    from kombu.exceptions import OperationalError

    def fail():
        raise OperationalError("test broker failure")

    monkeypatch.setattr("app.main.check_celery_ready", fail)
    assert client.get("/ready").status_code == 503


def test_me_requires_authentication(client):
    response = client.get("/api/auth/me")

    assert response.status_code == 401
    assert "error" in response.json()


def test_invalid_token(client):
    response = client.get(
        "/api/auth/me",
        headers={"Authorization": "Bearer invalid"},
    )

    assert response.status_code == 401


def test_password_login(client, registered_user):
    _, email, password = registered_user

    response = client.post(
        "/api/auth/login",
        json={
            "email": email,
            "password": password,
        },
    )

    assert response.status_code == 200

    token = response.json()["access_token"]

    response = client.get(
        "/api/auth/me",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 200
    assert response.json()["email"] == email
    assert "password_hash" not in response.json()


def test_wrong_password(client, registered_user):
    _, email, _ = registered_user
    response = client.post(
        "/api/auth/login",
        json={"email": email, "password": "wrong-password"},
    )
    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"


@pytest.mark.parametrize("password", ["wrong-password", "dummy-password"])
def test_unknown_email(client, password):
    response = client.post(
        "/api/auth/login",
        json={"email": f"{uuid4()}@example.com", "password": password},
    )
    assert response.status_code == 401


def test_password_hashing():
    password = "a-secure-test-password"
    first = hash_password(password)
    second = hash_password(password)
    assert first != password
    assert first != second
    assert verify_password(password, first)
    assert not verify_password("wrong-password", first)


def test_expired_token(client, registered_user):
    user_id, _, _ = registered_user
    now = datetime.now(UTC)
    token = jwt.encode(
        {"sub": str(user_id), "iss": ISSUER,
         "iat": now - timedelta(hours=2), "exp": now - timedelta(hours=1)},
        settings.jwt_secret.get_secret_value(),
        algorithm=ALGORITHM,
    )
    response = client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 401


def test_tampered_token(client, registered_user):
    user_id, _, _ = registered_user
    header, payload, signature = create_access_token(user_id).split(".")
    replacement = "A" if signature[0] != "A" else "B"
    token = ".".join((header, payload, replacement + signature[1:]))
    response = client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 401


def test_role_permissions():
    customer = User(id=uuid4(), role=UserRole.CUSTOMER.value)
    admin = User(id=uuid4(), role=UserRole.ADMIN.value)
    check_admin = require_roles(UserRole.ADMIN)

    assert check_admin(admin) is admin
    with pytest.raises(HTTPException) as error:
        check_admin(customer)
    assert error.value.status_code == 403


def test_owner_permissions():
    owner = User(id=uuid4(), role=UserRole.CUSTOMER.value)
    other = User(id=uuid4(), role=UserRole.CUSTOMER.value)
    admin = User(id=uuid4(), role=UserRole.ADMIN.value)

    require_owner_or_admin(owner, owner.id)
    require_owner_or_admin(admin, owner.id)
    with pytest.raises(HTTPException) as error:
        require_owner_or_admin(other, owner.id)
    assert error.value.status_code == 403


def test_token_uses_current_database_role(client, registered_user):
    user_id, _, _ = registered_user
    token = create_access_token(user_id)
    with SessionLocal.begin() as db:
        db.get(User, user_id).role = UserRole.ADMIN.value
    response = client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 200
    assert response.json()["role"] == "admin"


def test_create_actors(client, actor_payload):
    response = client.post(
        "/api/eval/actors",
        json=actor_payload,
    )

    assert response.status_code == 200

    result = response.json()

    assert len(result["riders"]) == 2
    assert len(result["restaurants"]) == 1
    assert len(result["customers"]) == 1

    rider = result["riders"][0]

    assert rider["capacity"] == 2

    response = client.get(
        "/api/auth/me",
        headers={"Authorization": f"Bearer {rider['token']}"},
    )

    assert response.status_code == 200
    assert response.json()["role"] == "rider"
    assert response.json()["id"] == rider["id"]

    assert (
        redis_client.geopos(
            "riders:geo",
            rider["id"],
        )[0]
        is not None
    )

    assert (
        redis_client.zscore(
            "riders:last_seen",
            rider["id"],
        )
        is not None
    )


def test_eval_disabled(client, actor_payload, monkeypatch):
    monkeypatch.setattr(
        settings,
        "enable_eval_endpoints",
        False,
    )

    response = client.post(
        "/api/eval/actors",
        json=actor_payload,
    )

    assert response.status_code == 404


@pytest.mark.parametrize(
    "field,value",
    [
        ("riders", -1),
        ("restaurants", -1),
        ("customers", -1),
        ("rider_capacity", 0),
    ],
)
def test_invalid_actor_input(
    client,
    actor_payload,
    field,
    value,
):
    actor_payload[field] = value

    response = client.post(
        "/api/eval/actors",
        json=actor_payload,
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"


@pytest.mark.parametrize("coordinates", [
    {"lat": 86, "lng": 0},
    {"lat": 0, "lng": 181},
    {"lat": -86, "lng": 0},
    {"lat": 0, "lng": -181},
])
def test_invalid_coordinates(client, actor_payload, coordinates):
    actor_payload["near"] = coordinates
    response = client.post("/api/eval/actors", json=actor_payload)
    assert response.status_code == 422


def test_zero_actors(client, actor_payload):
    actor_payload.update(riders=0, restaurants=0, customers=0)
    response = client.post("/api/eval/actors", json=actor_payload)
    assert response.status_code == 422


def test_redis_failure_rolls_back_actors(client, actor_payload, created_ids, monkeypatch):
    initialize = evaluator._initialize_rider_locations

    def write_then_fail(riders, request):
        initialize(riders, request)
        # Simulate an ambiguous network failure after Redis has accepted writes.
        raise RedisError("simulated Redis error")

    monkeypatch.setattr(evaluator, "_initialize_rider_locations", write_then_fail)
    response = client.post("/api/eval/actors", json=actor_payload)

    assert response.status_code == 503
    assert len(created_ids) == 4
    with SessionLocal() as db:
        for user_id in created_ids:
            assert db.get(User, user_id) is None
            assert db.get(Rider, user_id) is None
            assert db.get(Restaurant, user_id) is None
    for user_id in created_ids:
        assert redis_client.geopos(evaluator.RIDER_GEO_KEY, str(user_id))[0] is None
        assert redis_client.zscore(evaluator.RIDER_HEARTBEAT_KEY, str(user_id)) is None
