from datetime import datetime

from sqlalchemy import DateTime
from sqlalchemy.orm import Mapped, mapped_column

from models.db import Base

class QuizCompletedEvent(Base):
    __tablename__ = "quiz_completed_events"

    event_id: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
    event_type: Mapped[str] = mapped_column(nullable=False)
    user_id: Mapped[int] = mapped_column(nullable=False)
    quiz_id: Mapped[int] = mapped_column(nullable=False)
    attempt_number: Mapped[int] = mapped_column(nullable=False)
    attempt_id: Mapped[int] = mapped_column(nullable=False)
    score: Mapped[float] = mapped_column(nullable=False)
    completed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
