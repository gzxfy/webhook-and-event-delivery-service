from datetime import datetime
from pydantic import BaseModel

class QuizCompletedEventSchema(BaseModel):
    event_id: int
    user_id: int
    quiz_id: int
    attempt_id: int
    score: float
    completed_at: datetime

