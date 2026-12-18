"""Integration check against the migrated local PostgreSQL database.

Run: python -m unittest discover -s tests
All test records are rolled back when the check finishes.
"""

import unittest

from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app import app
from models.db import engine, get_session
from models.models import QuizCompletedEvent, Delivery, Endpoint
from sqlalchemy import func
import os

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
                    existing = set((await session.scalars(select(QuizCompletedEvent.event_id))).all())
                    event_id = 1
                    while event_id in existing:
                        event_id += 1
                    payload = {
                        "event_id": event_id,
                        "event_type": "quiz_completed",
                        "user_id": 42,
                        "quiz_id": 3,
                        "attempt_id": 101,
                        "attempt_number": 1,
                        "score": 8.0,
                        "completed_at": "2026-11-26T15:30:00Z",
                    }
                    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test", headers={"X-Ingest-Api-Key": os.environ["INGEST_API_KEY"]}) as client:
                        # Test successful event creation
                        created = await client.post("/events", json=payload)
                        self.assertEqual(created.status_code, 201, created.text)

                        # Test duplicate event creation
                        repeated = await client.post("/events", json=payload)
                        self.assertEqual(repeated.status_code, 200, repeated.text)

                        # Test that the number of deliveries matches the number of active endpoints
                        active = await session.scalar(
                        select(func.count()).select_from(Endpoint).where(Endpoint.is_active))
                        deliveries = await session.scalar(
                            select(func.count()).select_from(Delivery).where(Delivery.event_id == event_id)
                        )
                        self.assertEqual(deliveries, active)

                        # Test event creation with changed score
                        changed = await client.post(
                            "/events", json={**payload, "score": 9.0}
                        )
                        self.assertEqual(changed.status_code, 409, changed.text)

                        # Test missing required field (user_id)
                        missing_user = payload.copy()
                        del missing_user["user_id"]
                        invalid = await client.post("/events", json=missing_user)
                        self.assertEqual(invalid.status_code, 422, invalid.text)
                    # Test that the event was stored correctly in the database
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


    async def test_invalid_event_data(self):
        # Invalid requests must fail validation before the route uses a database.
        async def unused_session():
            yield None

        app.dependency_overrides[get_session] = unused_session
        payload = {
            "event_id": 1,
            "event_type": "quiz_completed",
            "user_id": 42,
            "quiz_id": 3,
            "attempt_id": 101,
            "attempt_number": 1,
            "score": 8.0,
            "completed_at": "2026-11-26T15:30:00Z",
        }
        cases = [
            ("score", -1.0),
            ("attempt_number", 0),
            ("attempt_id", 0),
            ("quiz_id", 0),
            ("user_id", 0),
            ("event_id", 0),
            ("completed_at", "2026-11-26T15:30:00"),
            # JSON numbers cannot represent NaN or infinity. Send strings
            # to exercise Pydantic's rejection rather than HTTPX's encoder.
            ("score", "NaN"),
            ("score", "Infinity"),
            ("score", "-Infinity"),
        ]
        try:
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test", headers={"X-Ingest-Api-Key": os.environ["INGEST_API_KEY"]}
            ) as client:
                for field, value in cases:
                    with self.subTest(field=field, value=value):
                        invalid_payload = {**payload, field: value}
                        response = await client.post("/events", json=invalid_payload)
                        self.assertEqual(response.status_code, 422, response.text)
                        locations = [error["loc"] for error in response.json()["detail"]]
                        self.assertIn(["body", field], locations)
        finally:
            app.dependency_overrides.pop(get_session, None)

    async def test_missing_or_wrong_api_key_is_rejected(self):
        # Requests without a valid key must get 401 and save nothing.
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
                    existing = set((await session.scalars(select(QuizCompletedEvent.event_id))).all())
                    event_id = 1
                    while event_id in existing:
                        event_id += 1
                    payload = {
                        "event_id": event_id,
                        "event_type": "quiz_completed",
                        "user_id": 42,
                        "quiz_id": 3,
                        "attempt_id": 101,
                        "attempt_number": 1,
                        "score": 8.0,
                        "completed_at": "2026-11-26T15:30:00Z",
                    }
                    cases = [
                        ("no key", {}),
                        ("wrong key", {"X-Ingest-Api-Key": "not-the-real-key"}),
                        # The admin token must not work for ingestion (least privilege).
                        ("admin token instead", {"X-Admin-Token": os.environ["ADMIN_TOKEN"]}),
                    ]
                    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
                        for name, headers in cases:
                            with self.subTest(case=name):
                                response = await client.post("/events", json=payload, headers=headers)
                                self.assertEqual(response.status_code, 401, response.text)

                    saved = await session.scalar(
                        select(func.count()).select_from(QuizCompletedEvent).where(
                            QuizCompletedEvent.event_id == event_id
                        )
                    )
                    self.assertEqual(saved, 0)
                finally:
                    app.dependency_overrides.pop(get_session, None)
                    await transaction.rollback()
        await engine.dispose()
