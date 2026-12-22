import hmac
from time import time

from app.core.config import settings


def main():
    secret = settings.payment_webhook_secret
    if secret is None or not secret.get_secret_value():
        raise RuntimeError("Configure payment webhook secret")

    raw_body = input("Enter exact JSON body: ").encode("utf-8")
    timestamp = str(int(time()))
    message = timestamp.encode("ascii") + b"." + raw_body

    digest = hmac.new(
        secret.get_secret_value().encode("utf-8"),
        message,
        "sha256",
    ).hexdigest()

    print(f"t={timestamp},v1={digest}")


if __name__ == "__main__":
    main()
