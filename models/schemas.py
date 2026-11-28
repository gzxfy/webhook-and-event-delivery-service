from pydantic import BaseModel, AwareDatetime, Field
from typing import Annotated, Literal

PostiveInt = Annotated[int, Field(ge=1, le=2**31 - 1)]

class QuizCompletedEventSchema(BaseModel):

    event_id: PostiveInt
    event_type: Literal["quiz_completed"]
    user_id: PostiveInt
    quiz_id: PostiveInt
    attempt_number: PostiveInt
    attempt_id: PostiveInt
    score: float = Field(ge=0, allow_inf_nan=False)
    completed_at: AwareDatetime

