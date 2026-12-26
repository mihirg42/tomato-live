"""Real HTTP/Celery workload against the private compose.load.yaml stack only.

Fresh dedicated DB required per run. Results are JSON; no credentials printed.
Simulated riders move and deliver promptly to recycle capacity. This is not
a traffic/food-preparation simulation or proof of production throughput.
"""

import argparse
import asyncio
from collections import Counter
import hmac
import json
import math
import os
import random
from time import monotonic, time
from uuid import uuid4

import httpx
from sqlalchemy import text
from sqlalchemy.engine import make_url

from app.core.config import settings
from app.db.session import SessionLocal

API = "http://127.0.0.1:8000"
LAT, LNG = 28.48, 77.18
TOTAL = 500


def guard(*, require_fresh=True):
    url = make_url(settings.database_url)
    if not (
        os.environ.get("LOAD_TEST_ONLY") == "tomato-load"
        and url.get_backend_name() == "postgresql"
        and url.host == "db"
        and url.database == "tomato_load"
        and settings.redis_url == "redis://redis:6379/0"
        and settings.celery_broker_url == "redis://redis:6379/2"
        and settings.enable_eval_endpoints
        and settings.payment_webhook_secret
        and settings.payment_webhook_secret.get_secret_value()
        == "simulator-only-webhook-secret"
    ):
        raise RuntimeError(
            "Refusing: run only inside the dedicated load Compose API service"
        )
    with SessionLocal() as db:
        name, users = db.execute(
            text("SELECT current_database(), (SELECT count(*) FROM users)")
        ).one()
        if name != "tomato_load" or (require_fresh and users):
            raise RuntimeError(
                "Use a fresh disposable load database; never reuse development data"
            )


# Each audit is one MVCC statement: compare counter, assigned active orders and
# unexpired pending offers in a consistent PostgreSQL snapshot.
AUDIT = text("""
WITH accepted AS (
  SELECT order_id, count(*) AS n, min(rider_id::text) AS rider
  FROM dispatch_offers WHERE status = 'ACCEPTED' GROUP BY order_id
), active AS (
  SELECT rider_id, count(*) AS n FROM orders
  WHERE rider_id IS NOT NULL AND status IN ('READY','PICKED_UP')
  GROUP BY rider_id
), reserved AS (
  SELECT rider_id, count(*) AS n FROM dispatch_offers
  WHERE status = 'PENDING' AND expires_at > now() GROUP BY rider_id
)
SELECT
  (SELECT count(*) FROM orders) AS orders,
  (SELECT count(*) FROM orders WHERE rider_id IS NOT NULL) AS assigned,
  (SELECT count(*) FROM orders WHERE status = 'DELIVERED') AS delivered,
  (SELECT count(*) FROM orders o LEFT JOIN accepted a ON o.id=a.order_id
    WHERE coalesce(a.n,0)>1
       OR (o.rider_id IS NOT NULL AND (coalesce(a.n,0)<>1 OR a.rider IS DISTINCT FROM o.rider_id::text))
       OR (o.rider_id IS NULL AND coalesce(a.n,0)<>0)) AS assignment_violations,
  (SELECT count(*) FROM riders r LEFT JOIN active a ON r.user_id=a.rider_id
    LEFT JOIN reserved p ON r.user_id=p.rider_id
    WHERE r.active_order_count<>coalesce(a.n,0)
       OR r.active_order_count<0
       OR r.active_order_count+coalesce(p.n,0)>r.capacity) AS capacity_violations,
  (SELECT coalesce(sum(active_order_count),0) FROM riders) AS active_slots
""")


def audit():
    with SessionLocal() as db:
        return dict(db.execute(AUDIT).mappings().one())


def percentile(values, q):
    if not values:
        return None
    sorted_values = sorted(values)
    return round(sorted_values[max(0, math.ceil(q * len(sorted_values)) - 1)], 3)


class Simulation:
    def __init__(self, args):
        self.args = args
        self.ready_started = {}
        self.created = set()
        self.delivered = set()
        self.accepted = {}
        self.latencies = []
        self.errors = Counter()
        self.http_codes = Counter()
        self.audit_samples = 0
        self.assignment_violations = 0
        self.capacity_violations = 0
        self.confirmed_double_assignment = 0
        self.created_times = []

    def headers(self, actor):
        return {"Authorization": "Bearer " + actor["token"]}

    async def request(self, client, method, path, *, allowed=(200,), **kwargs):
        try:
            response = await client.request(method, path, **kwargs)
        except httpx.HTTPError as exc:
            self.errors[type(exc).__name__] += 1
            raise RuntimeError(
                f"Transport failure: {method} {path.strip('/').split('/')[0]}"
            ) from None
        self.http_codes[str(response.status_code)] += 1
        if response.status_code not in allowed:
            self.errors[f"HTTP {response.status_code}"] += 1
            raise RuntimeError(
                f"Unexpected HTTP {response.status_code} on {method} {path.strip('/').split('/')[0]}"
            )
        return response

    async def pay(self, client, oid):
        body = json.dumps(
            {
                "id": str(uuid4()),
                "type": "payment.succeeded",
                "data": {"order_id": oid, "amount": TOTAL},
            },
            separators=(",", ":"),
        ).encode()
        stamp = str(int(time()))
        digest = hmac.new(
            settings.payment_webhook_secret.get_secret_value().encode(),
            stamp.encode() + b"." + body,
            "sha256",
        ).hexdigest()
        await self.request(
            client,
            "POST",
            "/api/payments/webhook",
            content=body,
            headers={
                "Content-Type": "application/json",
                "X-Signature": f"t={stamp},v1={digest}",
            },
        )

    async def status(self, client, oid, actor, status):
        return await self.request(
            client,
            "POST",
            f"/api/orders/{oid}/status",
            headers=self.headers(actor),
            json={"status": status},
        )

    # This method represents the initial lifecycle of one order.
    async def place(self, client, actor, restaurant, index, sem, start):
        await asyncio.sleep(
            max(
                0,
                start
                + index * self.args.submit_window / self.args.orders
                - monotonic(),
            )
        )
        async with sem:
            result = await self.request(
                client,
                "POST",
                "/api/orders",
                allowed=(201,),
                headers={**self.headers(actor), "Idempotency-Key": str(uuid4())},
                json={
                    "restaurant_id": restaurant["id"],
                    "total": TOTAL,
                    "delivery_lat": LAT + 0.01,
                    "delivery_lng": LNG + 0.01,
                },
            )
            oid = result.json()["id"]
            self.created.add(oid)
            self.created_times.append(monotonic() - start)
            await self.pay(client, oid)
            await self.status(client, oid, restaurant, "ACCEPTED")
            self.ready_started[oid] = monotonic()
            await self.status(client, oid, restaurant, "READY")

    async def heartbeats(self, client, rider, index):
        rng = random.Random(index)
        await asyncio.sleep(rng.uniform(0, 5))

        while True:
            # Keep simulated moving riders within dispatch radius; server stamps time.
            await self.request(
                client,
                "POST",
                f"/api/riders/{rider['id']}/location",
                headers=self.headers(rider),
                json={
                    "lat": LAT + rng.uniform(-0.01, 0.01),
                    "lng": LNG + rng.uniform(-0.01, 0.01),
                },
            )
            await asyncio.sleep(5)

    async def offers(self, client, rider):
        rid = rider["id"]
        await asyncio.sleep(random.uniform(0, 1))
        while True:
            result = await self.request(
                client, "GET", f"/api/riders/{rid}/offers", headers=self.headers(rider)
            )
            for offer in result.json()["offers"]:
                oid = offer["order_id"]
                result = await self.request(
                    client,
                    "POST",
                    f"/api/riders/{rid}/offers/{offer['offer_id']}/accept",
                    headers=self.headers(rider),
                    allowed=(200, 409),
                )
                if result.status_code == 409:
                    self.errors["offer conflict (409)"] += 1
                    continue
                data = result.json()
                if data["id"] != oid or data["rider_id"] != rid:
                    raise RuntimeError("Acceptance returned wrong order or rider")
                if oid in self.accepted:
                    if self.accepted[oid] != rid:
                        self.confirmed_double_assignment += 1
                    raise RuntimeError("Unexpected duplicate acceptance in simulator")
                self.accepted[oid] = rid
                if oid not in self.ready_started:
                    raise RuntimeError("Received offer for unknown load-test order")
                self.latencies.append(monotonic() - self.ready_started[oid])
                await self.status(client, oid, rider, "PICKED_UP")
                # Deliberately short simulated delivery to make capacity reusable.
                await asyncio.sleep(self.args.delivery_seconds)
                await self.status(client, oid, rider, "DELIVERED")
                self.delivered.add(oid)
            await asyncio.sleep(1)

    async def monitor(self):
        while True:
            sample = await asyncio.to_thread(audit)
            self.audit_samples += 1
            self.assignment_violations = max(
                self.assignment_violations, sample["assignment_violations"]
            )
            self.capacity_violations = max(
                self.capacity_violations, sample["capacity_violations"]
            )
            await asyncio.sleep(1)

    async def workload(self, client, actors):
        sem = asyncio.Semaphore(self.args.concurrency)
        start = monotonic()
        async with asyncio.TaskGroup() as group:
            background = [group.create_task(self.monitor())]
            for i, rider in enumerate(actors["riders"]):
                background.append(group.create_task(self.heartbeats(client, rider, i)))
                background.append(group.create_task(self.offers(client, rider)))
            jobs = [
                group.create_task(
                    self.place(
                        client,
                        actors["customers"][i % len(actors["customers"])],
                        actors["restaurants"][0],
                        i,
                        sem,
                        start,
                    )
                )
                for i in range(self.args.orders)
            ]
            await asyncio.gather(*jobs)
            while len(self.delivered) < self.args.orders:
                await asyncio.sleep(0.2)
            for task in background:
                task.cancel()

    async def run(self):
        limits = httpx.Limits(max_connections=10, max_keepalive_connections=10)
        async with httpx.AsyncClient(base_url=API, timeout=10, limits=limits) as client:
            # Worker start-up is outside the timed experiment.
            wait_until = monotonic() + 30
            while True:
                try:
                    ready = await client.get("/ready")
                    if ready.status_code == 200:
                        break
                except httpx.HTTPError:
                    pass
                if monotonic() >= wait_until:
                    raise RuntimeError("API or worker not ready after 30 seconds")
                await asyncio.sleep(1)
            actors = (
                await self.request(
                    client,
                    "POST",
                    "/api/eval/actors",
                    json={
                        "riders": self.args.riders,
                        "restaurants": 1,
                        "customers": min(self.args.orders, 100),
                        "near": {"lat": LAT, "lng": LNG},
                        "rider_capacity": 2,
                    },
                )
            ).json()
            started = monotonic()
            timed_out = False
            workload_failed = False
            try:
                await asyncio.wait_for(
                    self.workload(client, actors), timeout=self.args.deadline
                )
            except TimeoutError:
                timed_out = True
            except Exception as exc:
                workload_failed = True
                self.errors[type(exc).__name__] += 1
            elapsed = monotonic() - started
        final = await asyncio.to_thread(audit)
        ok = (
            not timed_out
            and not workload_failed
            and len(self.created)
            == len(self.accepted)
            == len(self.delivered)
            == self.args.orders
            and final["orders"]
            == final["assigned"]
            == final["delivered"]
            == self.args.orders
            and max(
                final["assignment_violations"],
                self.assignment_violations,
                self.confirmed_double_assignment,
            )
            == 0
            and max(final["capacity_violations"], self.capacity_violations) == 0
            and final["active_slots"] == 0
        )
        print(
            json.dumps(
                {
                    "passed": ok,
                    "requested_orders": self.args.orders,
                    "riders": self.args.riders,
                    "elapsed_seconds": round(elapsed, 3),
                    "deadline_seconds": self.args.deadline,
                    "submission_window_seconds": self.args.submit_window,
                    "created_by_deadline": len(self.created),
                    "last_create_seconds": (
                        round(max(self.created_times), 3)
                        if self.created_times
                        else None
                    ),
                    "accepted": len(self.accepted),
                    "delivered": len(self.delivered),
                    "ready_request_to_accept_response_seconds": {
                        "p50": percentile(self.latencies, 0.5),
                        "p95": percentile(self.latencies, 0.95),
                        "max": percentile(self.latencies, 1),
                    },
                    "confirmed_double_assignment": self.confirmed_double_assignment,
                    "audit_samples": self.audit_samples,
                    "sampled_assignment_violations_max": self.assignment_violations,
                    "sampled_capacity_violations_max": self.capacity_violations,
                    "final_db_audit": final,
                    "http_status_counts": dict(self.http_codes),
                    "errors": dict(self.errors),
                    "timed_out": timed_out,
                    "workload_failed": workload_failed,
                },
                indent=2,
                default=int,
            )
        )
        return 0 if ok else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--orders", type=int, default=200)
    parser.add_argument("--riders", type=int, default=100)
    parser.add_argument("--submit-window", type=float, default=60)
    parser.add_argument("--deadline", type=float, default=120)
    parser.add_argument("--concurrency", type=int, default=20)
    parser.add_argument("--delivery-seconds", type=float, default=0.25)
    args = parser.parse_args()
    if not (
        1 <= args.orders <= 1000
        and 1 <= args.riders <= 100
        and 0 <= args.submit_window < args.deadline <= 600
        and 1 <= args.concurrency <= 40
        and 0 <= args.delivery_seconds <= 10
    ):
        parser.error("Invalid workload bounds")
    guard()
    return asyncio.run(Simulation(args).run())


if __name__ == "__main__":
    raise SystemExit(main())
