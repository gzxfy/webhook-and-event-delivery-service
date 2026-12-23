import random
import time
from datetime import datetime, timedelta, timezone
import hashlib, hmac, json, time
import httpx
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession
import logging
from models.models import Delivery, DeliveryAttempt, Endpoint, QuizCompletedEvent
from models.schemas import QuizCompletedEventSchema

BASE_DELAY_SECONDS = 5 
MAX_DELAY_SECONDS = 3600  # not going to wait an hour
MAX_ATTEMPTS = 11 # not going to try forever
log = logging.getLogger("delivery")

# Deliver a pending delivery to its endpoint and record the attempt.
async def deliver(session: AsyncSession, delivery_id: int) -> Delivery | None:
    delivery = await session.get(Delivery, delivery_id)
    if delivery is None:
        return None
    if delivery.status != "pending":
        return delivery
    
    event = await session.get(QuizCompletedEvent, delivery.event_id)
    endpoint = await session.get(Endpoint, delivery.endpoint_id)

    if not endpoint or not endpoint.is_active:
        return delivery
    # Prepare the request body for the event
    body = QuizCompletedEventSchema.model_validate(event, from_attributes=True).model_dump(mode="json")
    previous = await session.scalar(select(func.count()).select_from(DeliveryAttempt).where(DeliveryAttempt.delivery_id == delivery.id))
    attempt_number = previous + 1
    delivery.attempt_count = delivery.attempt_count + 1  # Update the attempt count for every delivery attempt
    body_bytes = json.dumps(body).encode()  # convert into bytes
    timestamp = str(int(time.time())) # Gets current time
    message = f"{timestamp}.".encode() + body_bytes # timestamp + body_bytes
    signature = hmac.new(endpoint.secret.encode(), message, hashlib.sha256).hexdigest() # signature

    # sending the event to the endpoint
    status_code = None
    error = None
    start = time.perf_counter()
    try:    # Attempt to send the event to the endpoint
        async with httpx.AsyncClient(timeout=5.0) as client:   
            response = await client.post(endpoint.url, content=body_bytes, headers={
                "Content-Type": "application/json",
                "X-Webhook-Timestamp": timestamp,
                "X-Webhook-Signature": f"sha256={signature}",
                }
            )       # To the reciever
        # the receiver answered
        status_code = response.status_code
        if not response.is_success:
            # the receiver answered with an error
            error = f"HTTP_{status_code}"
    except httpx.TimeoutException: 
        error = "Timeout"   # The receiver took too long to respond
    except httpx.ConnectError:    # Nothing was listening
        error = "Connection error"
    except httpx.RequestError as exc:
        error = type(exc).__name__
    duration_ms = int((time.perf_counter() - start) * 1000)

    # Record the delivery attempt
    session.add(DeliveryAttempt(
        delivery_id=delivery_id,
        attempt_number=attempt_number,
        status_code=status_code,
        report=error,  # None means it succeeded
        duration_ms=duration_ms,
    ))

    if error is None:
        delivery.status = "succeeded"
        delivery.delivered_at = datetime.now(timezone.utc)
    else:
        now = datetime.now(timezone.utc)
        if is_retryable(status_code) and delivery.attempt_count < MAX_ATTEMPTS:
            delivery.status = "pending"
            next_attempt_at = now + timedelta(seconds=backoff_seconds(delivery.attempt_count))
            delivery.next_attempt_at = next_attempt_at
        else:
            delivery.status = "failed"

    await session.commit()  # saves both and removes lock
    log.info("delivery_attempt event_id=%s delivery_id=%s endpoint_id=%s attempt=%s status_code=%s error=%s duration_ms=%s outcome=%s" , 
                        delivery.event_id, delivery.id, delivery.endpoint_id, attempt_number, status_code, error, duration_ms, delivery.status)
    return delivery

# Determine if a delivery attempt should be retried based on the HTTP status code received.
def is_retryable(status_code: int | None) -> bool:
    # If the status code is None, it means there was no response from the receiver, which is considered retryable.
    if status_code is None:
        return True
    # Deciding if the delivery should be retryable based on too many requests (429) and 408 (Request Timeout) status codes, which are considered retryable.
    if status_code in (408, 429):  # 408 Request Timeout, 429 Too Many Requests
        return True
    # Status codes in the 5xx range (500-599) are considered retryable as they indicate server errors.
    return 500 <= status_code < 600

# function for how long to wait after the given failed attempt
def backoff_seconds(attempt_number: int) -> float:
    # Exponential backoff strategy: wait time doubles with each attempt, starting from 5 second.
    delay = random.uniform(0, BASE_DELAY_SECONDS * 2 ** (attempt_number - 1))
    return min(delay, MAX_DELAY_SECONDS)
    