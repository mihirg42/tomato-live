"""One authorized competition-environment order over HTTPS; no DB access."""
import argparse
import hmac
import json
from getpass import getpass
from time import monotonic, sleep, time
from urllib.parse import urlsplit
from uuid import uuid4

import httpx


def check(condition, message):
    if not condition:
        raise RuntimeError(message)


def auth(actor):
    return {"Authorization": f"Bearer {actor['token']}"}


def request(client, method, path, expected=200, **kwargs):
    response = client.request(method, path, **kwargs)
    check(response.status_code == expected,
          f"{method} {path}: HTTP {response.status_code}, expected {expected}")
    return response.json()


def read_event(lines, kind, status, timeout=25):
    deadline = monotonic() + timeout
    event = None
    for line in lines:
        check(monotonic() < deadline, f"Timed out waiting for {kind}/{status}")
        if line.startswith("event: "):
            event = line[7:]
            check(event != "tracking_error", "Tracking stream returned an error")
        elif line.startswith("data: ") and event == kind:
            data = json.loads(line[6:])
            if data["status"] == status:
                return data
    raise RuntimeError(f"Stream closed before {kind}/{status}")


def run(client, secret):
    request(client, "GET", "/health")
    ready = request(client, "GET", "/ready")
    check(ready["status"] == "ready", "Dependencies not ready")
    print("PASS health/readiness", flush=True)

    near = {"lat": 28.48, "lng": 77.18}
    actors = request(client, "POST", "/api/eval/actors", json={
        "riders": 1, "restaurants": 1, "customers": 1,
        "near": near, "rider_capacity": 1,
    })
    customer = actors["customers"][0]
    restaurant = actors["restaurants"][0]
    rider = actors["riders"][0]
    request(client, "GET", "/api/auth/me", headers=auth(customer))
    key = str(uuid4())
    headers = {**auth(customer), "Idempotency-Key": key}
    payload = {"restaurant_id": restaurant["id"], "total": 500,
               "delivery_lat": 28.49, "delivery_lng": 77.19}
    order = request(client, "POST", "/api/orders", 201,
                    headers=headers, json=payload)
    oid = order["id"]
    path = f"/api/orders/{oid}"
    retry = request(client, "POST", "/api/orders", headers=headers, json=payload)
    check(retry["id"] == oid, "Order idempotency failed")
    print("PASS actor provisioning and order retry", flush=True)

    body = json.dumps({"id": str(uuid4()), "type": "payment.succeeded",
                       "data": {"order_id": oid, "amount": 500}}).encode()
    stamp = str(int(time()))
    digest = hmac.new(secret.encode(), stamp.encode() + b"." + body,
                      "sha256").hexdigest()
    signed = {"X-Signature": f"t={stamp},v1={digest}",
              "Content-Type": "application/json"}
    for expected in ("processed", "already_processed"):
        payment = request(client, "POST", "/api/payments/webhook",
                          content=body, headers=signed)
        check(payment["status"] == expected, "Payment deduplication failed")
    print("PASS signed payment and deduplication", flush=True)

    def status(actor, value):
        order = request(client, "POST", path + "/status",
                        headers=auth(actor), json={"status": value})
        check(order["status"] == value, f"Expected {value}")

    rider_path = f"/api/riders/{rider['id']}"
    request(client, "POST", rider_path + "/location", headers=auth(rider), json=near)
    status(restaurant, "ACCEPTED")
    status(restaurant, "READY")
    started = monotonic()
    while monotonic() - started < 30:
        request(client, "POST", rider_path + "/location", headers=auth(rider), json=near)
        offers = request(client, "GET", rider_path + "/offers", headers=auth(rider))
        offer = next((o for o in offers["offers"] if o["order_id"] == oid), None)
        if offer:
            assigned = request(client, "POST",
                               rider_path + f"/offers/{offer['offer_id']}/accept",
                               headers=auth(rider))
            check(assigned["rider_id"] == rider["id"], "Incorrect rider assignment")
            break
        sleep(1)
    else:
        raise RuntimeError("No offer for the test rider within 30 seconds")
    print("PASS dispatch and assignment", flush=True)

    answer = request(client, "POST", "/api/support/ask", headers=auth(customer),
                     json={"order_id": oid, "question": "Where is my order and why is it late?"})
    check(answer["order_status"] == "READY", "Support returned incorrect order status")
    print("Support source:", answer["source"], flush=True)

    request(client, "GET", "/health")
    with client.stream("GET", path + "/track", headers=auth(customer)) as stream:
        check(stream.status_code == 200, "Tracking stream failed")
        check(stream.headers.get("content-type", "").startswith("text/event-stream"),
              "Expected SSE response")
        lines = stream.iter_lines()
        read_event(lines, "snapshot", "READY")
        status(rider, "PICKED_UP")
        read_event(lines, "update", "PICKED_UP")
        status(rider, "DELIVERED")
        read_event(lines, "update", "DELIVERED")
    final = request(client, "GET", path, headers=auth(customer))
    check(final["status"] == "DELIVERED", "Order did not complete")
    print("PASS public SSE snapshot, updates and delivery", flush=True)
    check(answer["source"] == "llm_tool", "Delivery passed; live LLM fell back")
    print("PASS all deployment smoke checks", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("api_url", help="Your own deployed HTTPS API origin")
    args = parser.parse_args()
    url = urlsplit(args.api_url)
    check(url.scheme == "https" and url.hostname and not url.username
          and not url.password and url.path in ("", "/") and not url.query
          and not url.fragment, "Supply the HTTPS origin only")
    print("Creates 3 test actors and one synthetic order; use only your evaluation environment.")
    secret = getpass("Payment webhook secret: ")
    check(bool(secret), "A payment webhook secret is required")
    with httpx.Client(base_url=args.api_url.rstrip("/"), timeout=30,
                      follow_redirects=False) as client:
        run(client, secret)


if __name__ == "__main__":
    main()
