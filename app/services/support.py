import time
import random
import re

from typing import Literal
from uuid import UUID

import httpx
from fastapi.security import HTTPAuthorizationCredentials

from app.core.config import settings
from app.services.tracking import get_tracking_snapshot

Intent = Literal["tracking", "delay", "both"]


ORDER_TOOL = {
    "name": "get_order_context",
    "description": (
        "Retrieve the authenticated customer's current "
        "order status, rider location, ETA and observed "
        "delay classification. Use tracking for questions "
        "about location or arrival time, and delay for "
        "questions about why an order is late. Use both when "
        "the customer asks for tracking and a delay explanation."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "intent": {
                "type": "STRING",
                "enum": ["tracking", "delay", "both"],
            }
        },
        "required": ["intent"],
    },
}

DELAY_MESSAGES = {
    "PAYMENT_PENDING": ("Payment is still pending."),
    "RESTAURANT_ACCEPTANCE_PENDING": (
        "The restaurant has not yet accepted the paid order."
    ),
    "PREPARATION_TAKING_LONG": (
        "The order has been in preparation for an extended period."
    ),
    "AWAITING_RIDER": ("The ready order is still awaiting rider assignment."),
    "PICKUP_PENDING": ("The assigned rider has not yet collected the order."),
    "DELIVERY_TAKING_LONG": ("The order has been in transit for an extended period."),
    "RIDER_LOCATION_UNAVAILABLE": (
        "Fresh rider location is unavailable. "
        "The exact cause of any delay cannot be determined."
    ),
    "NO_DELAY_DETERMINED": (
        "No specific delay can be established from the available data."
    ),
    "NOT_APPLICABLE": ("The order is no longer active."),
}


def request_tool_call(question: str) -> Intent:
    if settings.llm_api_key is None:
        raise ValueError("LLM provider not configured")
    MAX_ATTEMPTS = 3

    for attempt in range(MAX_ATTEMPTS):
        response = httpx.post(
            (
                "https://generativelanguage.googleapis.com"
                f"/v1beta/models/{settings.llm_model}:generateContent"
            ),
            headers={
                "x-goog-api-key": (settings.llm_api_key.get_secret_value()),
                "Content-Type": "application/json",
            },
            json={
                "systemInstruction": {
                    "parts": [
                        {
                            "text": (
                                "You are an order support assistant. "
                                "Classify the customer's question as "
                                "tracking, delay, or both. "
                                "Use both for questions asking for tracking "
                                "and a delay explanation together. "
                                "Request exactly one get_order_context "
                                "function call. "
                                "Do not invent order information. "
                                "Do not answer the question directly."
                            )
                        }
                    ]
                },
                "contents": [
                    {
                        "role": "user",
                        "parts": [{"text": question}],
                    }
                ],
                "tools": [{"functionDeclarations": [ORDER_TOOL]}],
                "generationConfig": {
                    "candidateCount": 1,
                    "maxOutputTokens": 256,
                    "thinkingConfig": {
                        "thinkingLevel": "minimal",
                    },
                },
            },
            timeout=settings.llm_timeout_seconds,
        )
        if response.status_code not in {502, 503, 504} or attempt == MAX_ATTEMPTS - 1:
            response.raise_for_status()
            break

        delay = (2**attempt) + random.uniform(0, 0.5)
        time.sleep(delay)

    result = response.json()

    parts = result["candidates"][0]["content"]["parts"]

    calls = [part["functionCall"] for part in parts if "functionCall" in part]

    if len(calls) != 1:
        raise ValueError("Unexpected tool call count")

    function = calls[0]

    if function["name"] != "get_order_context":
        raise ValueError("Unsupported tool")

    arguments = function["args"]

    if not isinstance(arguments, dict):
        raise ValueError("Invalid tool arguments")

    if set(arguments) != {"intent"}:
        raise ValueError("Unexpected tool arguments")

    intent = arguments["intent"]

    if intent not in ("tracking", "delay", "both"):
        raise ValueError("Unsupported intent")

    return intent


def get_order_context(
    order_id: UUID,
    credentials: HTTPAuthorizationCredentials | None,
) -> dict:
    return get_tracking_snapshot(
        order_id,
        credentials,
        customer_only=True,
    )


def render_answer(
    context: dict,
    intent: Intent,
) -> str:
    status = context["status"].replace("_", " ").lower()

    parts = [f"Your order status is {status}."]

    if intent in ("tracking", "both"):
        location = context["rider_location"]

        if location is not None:
            parts.append(
                "Latest rider coordinates: "
                f"{location['lat']:.5f}, "
                f"{location['lng']:.5f}."
            )

        elif context["rider_location_state"] not in (
            "NOT_APPLICABLE",
            "NOT_ASSIGNED",
        ):
            parts.append("Fresh rider location is unavailable.")

    eta = context["eta_minutes"]

    if eta is not None and context["status"] != "DELIVERED":
        parts.append(f"Estimated arrival in {eta} minutes.")

    elif context["status"] not in (
        "DELIVERED",
        "CANCELLED",
    ):
        parts.append("An ETA cannot currently be calculated.")

    if intent in ("delay", "both"):
        parts.append(DELAY_MESSAGES[context["delay_reason"]])

    return " ".join(parts)


def answer_question(
    order_id: UUID,
    question: str,
    credentials: HTTPAuthorizationCredentials | None,
) -> dict:

    # Check authorization before calling an external provider.
    get_order_context(order_id, credentials)

    source = "llm_tool"

    try:
        intent = request_tool_call(question)

    except (
        httpx.HTTPError,
        ValueError,
        KeyError,
        IndexError,
        TypeError,
        AttributeError,
    ):
        source = "fallback"

        # Match complete words so "anywhere" does not match "where".
        words = set(re.findall(r"\b\w+\b", question.casefold()))
        wants_delay = bool(
            words & {"late", "delay", "delayed", "delays", "why", "overdue"}
        )
        wants_tracking = bool(
            words & {
                "where", "location", "track", "tracking", "eta",
                "when", "arrival", "arrive", "coordinates",
            }
        )

        if wants_delay and wants_tracking:
            intent = "both"
        elif wants_delay:
            intent = "delay"
        else:
            intent = "tracking"

    # Retrieve current facts after the potentially slow LLM call.
    context = get_order_context(
        order_id,
        credentials,
    )

    answer = render_answer(context, intent)

    return {
        "answer": answer,
        "source": source,
        "order_status": context["status"],
        "eta_minutes": context["eta_minutes"],
        "delay_reason": context["delay_reason"],
    }
