import unittest
from datetime import datetime, timezone
from unittest.mock import patch

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from delivery import deliver
from models.db import engine
from models.models import (
    Delivery,
    DeliveryAttempt,
    Endpoint,
    QuizCompletedEvent,
)

# Test suite for delivery functionality
class DeliveryTests(unittest.IsolatedAsyncioTestCase):
    async def test_receiver_500_marks_delivery_failed(self):
        try:
            async with engine.connect() as connection:
                transaction = await connection.begin()

                try:
                    async with AsyncSession(
                        bind=connection,
                        join_transaction_mode="create_savepoint",
                        expire_on_commit=False,
                    ) as session:
                        # 1. Create the records deliver() needs.
                        existing_ids = set(
                            (await session.scalars(
                                select(QuizCompletedEvent.event_id)
                            )).all()
                        )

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

                        endpoint = Endpoint(
                            url="https://receiver.test/webhook",
                            is_active=True,
                        )

                        session.add_all([event, endpoint])
                        await session.flush()

                        delivery_record = Delivery(
                            event_id=event.event_id,
                            endpoint_id=endpoint.id,
                            status="pending",
                        )

                        session.add(delivery_record)
                        await session.flush()

                        # 2. Define what the fake receiver returns.
                        def fake_receiver(request):
                            self.assertEqual(request.method, "POST")
                            self.assertEqual(
                                str(request.url), endpoint.url
                            )
                            return httpx.Response(500)

                        fake_client = httpx.AsyncClient(
                            transport=httpx.MockTransport(fake_receiver),
                            timeout=5.0,
                        )

                        # 3. Run the real delivery function with fake HTTP.
                        with patch(
                            "delivery.httpx.AsyncClient",
                            return_value=fake_client,
                        ):
                            result = await deliver(
                                session, delivery_record.id
                            )

                        # 4. Check the recorded outcome.
                        self.assertEqual(result.status, "failed")
                        self.assertIsNone(result.delivered_at)

                        attempts = (
                            await session.scalars(
                                select(DeliveryAttempt).where(
                                    DeliveryAttempt.delivery_id
                                    == delivery_record.id
                                )
                            )
                        ).all()

                        self.assertEqual(len(attempts), 1)
                        self.assertEqual(attempts[0].status_code, 500)
                        self.assertEqual(attempts[0].report, "HTTP 500")
                finally:
                    await transaction.rollback()
        finally:
            await engine.dispose()