import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from delivery import deliver
from models.db import engine
from models.models import Delivery, DeliveryAttempt, Endpoint, QuizCompletedEvent


class DeliveryTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        # Runs before EACH test: open a transaction that asyncTearDown will roll back.
        self.connection = await engine.connect()
        self.transaction = await self.connection.begin()
        self.session = AsyncSession(
            bind=self.connection,
            join_transaction_mode="create_savepoint",
            expire_on_commit=False,
        )

    async def asyncTearDown(self):
        # Runs after EACH test, even if it failed: undo everything the test wrote.
        await self.session.close()
        await self.transaction.rollback()
        await self.connection.close()
        await engine.dispose()

    async def deliver_with_response(self, status_code):
        """Create an event, endpoint and delivery, then run deliver() against a
        fake receiver that answers with status_code. Returns (delivery, attempts)."""
        session = self.session

        # 1. Create the records deliver() needs.
        existing_ids = set((await session.scalars(select(QuizCompletedEvent.event_id))).all())
        event_id = 1
        while event_id in existing_ids:
            event_id += 1

        event = QuizCompletedEvent(
            event_id=event_id,
            event_type="quiz_completed",
            user_id=42,
            quiz_id=3,
            attempt_id=101,
            attempt_number=1,
            score=8.0,
            completed_at=datetime.now(timezone.utc),
        )
        endpoint = Endpoint(url="https://receiver.test/webhook", is_active=True)
        session.add_all([event, endpoint])
        await session.flush()

        delivery = Delivery(event_id=event.event_id, endpoint_id=endpoint.id, status="pending")
        session.add(delivery)
        await session.flush()

        # 2. A fake receiver that always answers with status_code.
        def fake_receiver(request):
            return httpx.Response(status_code)

        fake_client = httpx.AsyncClient(transport=httpx.MockTransport(fake_receiver))

        # 3. Run the real deliver(), with httpx.AsyncClient swapped for the fake one.
        with patch("delivery.httpx.AsyncClient", return_value=fake_client):
            result = await deliver(session, delivery.id)

        # 4. Read back the attempt history.
        attempts = (await session.scalars(
            select(DeliveryAttempt).where(DeliveryAttempt.delivery_id == delivery.id)
        )).all()
        return result, attempts

    async def test_receiver_400_marks_delivery_failed(self):
        delivery, attempts = await self.deliver_with_response(400)

        self.assertEqual(delivery.status, "failed")
        self.assertIsNone(delivery.delivered_at)
        self.assertEqual(len(attempts), 1)
        self.assertEqual(attempts[0].status_code, 400)
        self.assertEqual(attempts[0].report, "HTTP_400")

    async def test_receiver_500_schedules_retry(self):
        before = datetime.now(timezone.utc)
        delivery, attempts = await self.deliver_with_response(500)
        after = datetime.now(timezone.utc)

        self.assertEqual(delivery.status, "pending")
        self.assertIsNone(delivery.delivered_at)
        # Full jitter: the first retry lands somewhere in the next 0-5 seconds
        self.assertGreaterEqual(delivery.next_attempt_at, before)
        self.assertLessEqual(delivery.next_attempt_at, after + timedelta(seconds=5))
        self.assertEqual(len(attempts), 1)
        self.assertEqual(attempts[0].status_code, 500)
        self.assertEqual(attempts[0].report, "HTTP_500")