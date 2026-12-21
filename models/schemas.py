from pydantic import BaseModel, AwareDatetime, Field
from typing import Annotated, Literal

PositiveInt = Annotated[int, Field(ge=1, le=2**31 - 1)]

class QuizCompletedEventSchema(BaseModel):

    event_id: PositiveInt
    event_type: Literal["quiz_completed"]
    user_id: PositiveInt
    quiz_id: PositiveInt | None = None
    attempt_number: PositiveInt
    attempt_id: PositiveInt
    score: float = Field(ge=0, allow_inf_nan=False)
    completed_at: AwareDatetime

