from fastapi import Depends, FastAPI, HTTPException, Response
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from models.db import get_session
from models.models import QuizCompletedEvent
from models.schemas import QuizCompletedEventSchema

app = FastAPI()

@app.get("/")
def read_root():
    return {"Hello": "World"}

# Endpoint to receive quiz completed events
@app.post("/events", status_code=201)
async def receive_event(
    event: QuizCompletedEventSchema,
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

    if inserted_id is None:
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

    await session.commit()
    return {
        "message": "Event saved successfully",
        "event_id": inserted_id,
    }
