from datetime import datetime, timezone

from fastapi import Depends, FastAPI, HTTPException, Response, Header
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from models.db import get_session
from delivery import deliver
from models.models import QuizCompletedEvent, Delivery, Endpoint, DeliveryAttempt
from models.schemas import QuizCompletedEventSchema
from sqlalchemy import select, text, update, func
import os, secrets

app = FastAPI()

# dependencies to require admin token for certain endpoints
def require_admin_token(x_admin_token: str | None = Header(default=None)):
    # FastAPI reads the "X-Admin-Token" header (underscores become hyphens)
    expected = os.environ["ADMIN_TOKEN"]
    if x_admin_token is None or not secrets.compare_digest(x_admin_token, expected):
        raise HTTPException(status_code=401, detail="invalid or missing admin token")

def require_ingest_api_key(x_ingest_api_key: str | None = Header(default=None)):
    expected = os.environ["INGEST_API_KEY"]
    if x_ingest_api_key is None or not secrets.compare_digest(x_ingest_api_key, expected):
        raise HTTPException(status_code=401, detail="invalid or missing ingest api key")

# Routes
@app.get("/")
def read_root():
    return {"Hello": "World"}

# Endpoint to receive quiz completed events
@app.post("/events", dependencies=[Depends(require_ingest_api_key)], status_code=201)
async def receive_event(
    event: QuizCompletedEventSchema,            # This returns 422 if the event schema is invalid
    response: Response,
    session: AsyncSession = Depends(get_session),     
):
    values = event.model_dump()
    statement = (
        insert(QuizCompletedEvent)
        .values(**values)
        .on_conflict_do_nothing(index_elements=["event_id"])
        .returning(QuizCompletedEvent.event_id)
    )
    result = await session.execute(statement)
    inserted_id = result.scalar_one_or_none()

    if inserted_id is None:                             # Event ID already exists in the database then return 200 / different data = 409
        existing = await session.get(QuizCompletedEvent, event.event_id)
        if existing is None or any(
            getattr(existing, field) != value for field, value in values.items()
        ):
            raise HTTPException(
                status_code=409,
                detail="Event ID already exists with different data",
            )
        await session.commit()
        response.status_code = 200
        return {"message": "Event already received", "event_id": event.event_id}

    endpoint_ids = (await session.scalars(              # Fetch all active endpoint IDs from the database
        select(Endpoint.id)
        .where(Endpoint.is_active)
    )).all()

    if endpoint_ids:                    # If there are active endpoints, create delivery records for the event
        # This ensures that each active endpoint receives a delivery record for the event
        await session.execute(
            insert(Delivery)
            .values([{"event_id": inserted_id, "endpoint_id": eid} for eid in endpoint_ids])
            .on_conflict_do_nothing(index_elements=["event_id", "endpoint_id"])
        )

    await session.commit()
    return {                        # Return a success message with the event ID
        "message": "Event saved successfully",
        "event_id": inserted_id,
    }


# Endpoint to trigger delivery of a pending event to its endpoint
@app.post("/deliveries/{delivery_id}/deliver")
async def deliver_event(delivery_id: int, session: AsyncSession = Depends(get_session), dependencies=[Depends(require_admin_token)]):
    delivery = await deliver(session, delivery_id)
    if delivery is None:
        raise HTTPException(status_code=404, detail="Delivery not found")
    return {"delivery_id": delivery_id, "status": delivery.status}

# manual replay for delivery
@app.post("/deliveries/{delivery_id}/replay")
async def replay_event(delivery_id: int, session: AsyncSession = Depends(get_session), dependencies=[Depends(require_admin_token)]):
    delivery = await session.get(Delivery, delivery_id)
    if delivery is None:
        raise HTTPException(status_code=404, detail="Delivery not found")
    
    if delivery.status == "failed":
        result = await session.execute(
            update(Delivery)
            .where(Delivery.id == delivery_id, Delivery.status == "failed")
            .values(status="pending", next_attempt_at=func.now(), attempt_count=0)
            .returning(Delivery.id)
        )
        replayed_id = result.scalar_one_or_none()
        if replayed_id is None:
            raise HTTPException(status_code=409, detail="Delivery was changed by another request")
        else:
            await session.commit()
            return {"message": "Delivery has been manually replayed", "delivery_id": replayed_id}
    else:
        raise HTTPException(status_code=409, detail="Delivery is not in failed state")


    
# Metric route
@app.get("/metrics", dependencies=[Depends(require_admin_token)])
async def get_metrics(session: AsyncSession = Depends(get_session)):
    statement = select(Delivery.status, func.count()).group_by(Delivery.status)
    result = await session.execute(statement)
    delivery_counts = {status: count for status, count in result.fetchall()}
    queue_depth = await session.scalar(
        select(func.count())
        .select_from(Delivery)
        .join(Endpoint, Delivery.endpoint_id == Endpoint.id)
        .where(Delivery.next_attempt_at <= func.now(), Delivery.status == "pending", Endpoint.is_active)
    )
    oldest_due = await session.scalar(
        select(func.min(Delivery.next_attempt_at))
        .join(Endpoint, Delivery.endpoint_id == Endpoint.id)
        .where(Delivery.next_attempt_at <= func.now(), Delivery.status == "pending", Endpoint.is_active)
    )
    oldest_pending_age_seconds = (
        int((datetime.now(timezone.utc) - oldest_due).total_seconds()) if oldest_due else None
    )
    avg_duration = await session.scalar(
        select(func.avg(DeliveryAttempt.duration_ms))
        .where(DeliveryAttempt.attempted_at >= func.now() - text("interval '1 hour'"))
    )
    round_avg_duration = round(avg_duration, 1) if avg_duration is not None else None
    return {"deliveries": delivery_counts, 
            "queue_depth": queue_depth,
            "oldest_pending_age_seconds": oldest_pending_age_seconds,
            "avg_duration_ms_last_hour": round_avg_duration
            }
