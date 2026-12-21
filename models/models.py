from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, UniqueConstraint, func, text
import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column

from models.db import Base

class QuizCompletedEvent(Base):
    __tablename__ = "quiz_completed_events"

    event_id: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
    event_type: Mapped[str] = mapped_column()
    user_id: Mapped[int] = mapped_column()
    quiz_id: Mapped[int | None] = mapped_column()
    attempt_number: Mapped[int] = mapped_column()
    attempt_id: Mapped[int] = mapped_column()
    score: Mapped[float] = mapped_column()
    completed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))

class Endpoint(Base):
    __tablename__ = "endpoints"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    url: Mapped[str] = mapped_column()
    is_active: Mapped[bool] = mapped_column(server_default=sa.true())
    secret: Mapped[str] = mapped_column(server_default=text("gen_random_uuid()::text"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

class Delivery(Base):
    __tablename__ = "deliveries"
    __table_args__ = (UniqueConstraint("event_id", "endpoint_id", name="uq_delivery_event_endpoint"),)

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    event_id: Mapped[int] = mapped_column(ForeignKey("quiz_completed_events.event_id"))
    endpoint_id: Mapped[int] = mapped_column(ForeignKey("endpoints.id"))
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(server_default="pending")
    attempt_count: Mapped[int] = mapped_column(server_default="0")
    next_attempt_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

class DeliveryAttempt(Base):
    __tablename__ = "delivery_attempts"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    delivery_id: Mapped[int] = mapped_column(ForeignKey("deliveries.id"))
    attempt_number: Mapped[int] = mapped_column()
    attempted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    status_code: Mapped[int | None] = mapped_column()
    report: Mapped[str | None] = mapped_column()
    duration_ms: Mapped[int] = mapped_column()
