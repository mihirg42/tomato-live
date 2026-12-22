import hmac

from time import time
from app.core.config import settings

raw_body = input("Enter exact JSON body: ").encode("utf-8")

timestamp = str(int(time()))

message = timestamp.encode("ascii") + b"." + raw_body

secret = settings.payment_webhook_secret.get_secret_value()

digest = hmac.new(
    secret.encode("utf-8"),
    message,
    "sha256",
).hexdigest()

print(f"t={timestamp},v1={digest}")
