import hmac
import json

from decimal import Decimal
from time import time
from uuid import UUID, uuid4

import httpx

from app.core.config import settings


def main():
    order_id = UUID(input("Order ID: ").strip())

    amount = Decimal(input("Amount: ").strip())

    event = {
        "id": str(uuid4()),
        "type": "payment.succeeded",
        "data": {
            "order_id": str(order_id),
            "amount": float(amount),
        },
    }

    raw_body = json.dumps(event).encode("utf-8")

    timestamp = str(int(time()))

    secret = settings.payment_webhook_secret

    if not secret or not secret.get_secret_value():
        raise RuntimeError("Configure payment webhook secret")

    digest = hmac.new(
        secret.get_secret_value().encode("utf-8"),
        timestamp.encode("ascii") + b"." + raw_body,
        "sha256",
    ).hexdigest()

    headers = {
        "X-Signature": f"t={timestamp},v1={digest}",
        "Content-Type": "application/json",
    }

    for _ in range(2):
        response = httpx.post(
            "http://localhost:8000/api/payments/webhook",
            content=raw_body,
            headers=headers,
        )

        print(response.status_code)
        print(response.json())


if __name__ == "__main__":
    main()
