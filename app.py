from fastapi import FastAPI
from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession
from models.db import get_session
from sqlalchemy.ext.asyncio import AsyncSession

from models.schemas import QuizCompletedEventSchema

app = FastAPI()

@app.get("/")
def read_root():
    return {"Hello": "World"}

@app.post("/events")
def recieve_event(event: QuizCompletedEventSchema, session: AsyncSession = Depends(get_session)):
    return {
        "message": "Event received successfully",
        "event_id": event.event_id
    }
