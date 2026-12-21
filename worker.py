import asyncio
import logging

from sqlalchemy import func, select

from delivery import deliver
from models.db import SessionFactory
from models.models import Delivery, Endpoint

# Worker for processing pending deliveries asynchronously
log = logging.getLogger("worker")

POLL_INTERVAL_SECONDS = 2
# BATCH_SIZE = 10

# fetch pending delivery IDs from the database in batches (up to BATCH_SIZE)
# This function is currently commented out and not used in the worker loop.
# async def fetch_pending_ids() -> list[int]:
#     # A session outside of fast API
#     async with SessionFactory() as session:
#         ids = (await session.scalars(
#             select(Delivery.id)
#             .join(Endpoint, Delivery.endpoint_id == Endpoint.id)
#             .where(Delivery.status == "pending", Endpoint.is_active)
#             .order_by(Delivery.id)
#             .limit(BATCH_SIZE)
#         )).all()
#         return ids
    

# claim and deliver one delivery
async def process_next() -> bool:
    async with SessionFactory() as session:      # a fresh session for each delivery
        delivery_id = (await session.scalars(
            select(Delivery.id)
            .join(Endpoint, Delivery.endpoint_id == Endpoint.id)
            .where(Delivery.next_attempt_at <= func.now(), Delivery.status == "pending", Endpoint.is_active)
            .order_by(Delivery.next_attempt_at)
            .limit(1)
            .with_for_update(skip_locked=True, of=Delivery)  # lock the row to prevent concurrent processing
        )).first()

        if delivery_id is None:
            return False
        
        try:
            delivery = await deliver(session, delivery_id)
            status = delivery.status if delivery else "not found"
            log.info("delivery %s finished with status %s", delivery_id, status)
        except Exception:
            log.exception("delivery %s crashed", delivery_id)
        return True

async def run_worker() -> None:
    log.info("worker started")
    while True:
        did_work = await process_next()
        if not did_work:
            await asyncio.sleep(POLL_INTERVAL_SECONDS)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    asyncio.run(run_worker())