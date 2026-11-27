"""Integration check against the migrated local PostgreSQL database.

Run: python -m unittest discover -s tests
All test records are rolled back when the check finishes.
"""

import unittest

from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app import app
from models.db import engine, get_session
from models.models import QuizCompletedEvent


class EventIngestionTests(unittest.IsolatedAsyncioTestCase):
    async def test_ingestion_and_retries(self):
        engine.echo = False
        async with engine.connect() as connection:
            transaction = await connection.begin()
            async with AsyncSession(
                bind=connection,
                join_transaction_mode="create_savepoint",
                expire_on_commit=False,
            ) as session:
                async def test_session():
                    yield session

                app.dependency_overrides[get_session] = test_session
                try:
                    existing = set((await session.scalars(
                        select(QuizCompletedEvent.event_id)
                    )).all())
                    event_id = -1
                    while event_id in existing:
                        event_id -= 1
                    payload = {
                        "event_id": event_id,
                        "user_id": 42,
                        "quiz_id": 3,
                        "attempt_id": 101,
                        "score": 8.0,
                        "completed_at": "2026-11-26T15:30:00Z",
                    }
                    async with AsyncClient(
                        transport=ASGITransport(app=app), base_url="http://test"
                    ) as client:
                        created = await client.post("/events", json=payload)
                        self.assertEqual(created.status_code, 201, created.text)
                        repeated = await client.post("/events", json=payload)
                        self.assertEqual(repeated.status_code, 200, repeated.text)
                        changed = await client.post(
                            "/events", json={**payload, "score": 9.0}
                        )
                        self.assertEqual(changed.status_code, 409, changed.text)
                        missing_user = payload.copy()
                        del missing_user["user_id"]
                        invalid = await client.post("/events", json=missing_user)
                        self.assertEqual(invalid.status_code, 422, invalid.text)

                    rows = (await session.scalars(
                        select(QuizCompletedEvent).where(
                            QuizCompletedEvent.event_id == event_id
                        )
                    )).all()
                    self.assertEqual(len(rows), 1)
                    self.assertEqual(rows[0].score, 8.0)
                finally:
                    app.dependency_overrides.pop(get_session, None)
                    await transaction.rollback()
        await engine.dispose()
