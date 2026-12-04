"""Job handlers + standalone worker process.

The web app runs a worker in-process by default (RUN_WORKER_IN_APP=true), which is enough for one
container. To scale, set RUN_WORKER_IN_APP=false on the web service and run this separately:

    python -m app.worker
"""

import asyncio
import logging
import signal

from app.config import settings
from app.conversation import Conversation, Inbound, StatusUpdate
from app.jobs import PAYMENT_REMINDER, QUOTE_EXPIRE, QUOTE_NUDGE, RATE_ALIASES, WA_INBOUND, WA_STATUS, Handler, Worker

log = logging.getLogger(__name__)



def build_handlers(conversation: Conversation) -> dict[str, Handler]:
    async def wa_inbound(payload: dict) -> None:
        await conversation.handle(Inbound(**payload))

    async def wa_status(payload: dict) -> None:
        await conversation.handle_status(StatusUpdate(**payload))

    async def quote_nudge(payload: dict) -> None:
        await conversation.nudge_quote(payload["quote_id"], payload["n"])

    async def payment_reminder(payload: dict) -> None:
        await conversation.remind_payment(payload["quote_id"], payload["n"])

    async def quote_expire(payload: dict) -> None:
        await conversation.expire_quote(payload["quote_id"])

    async def rate_aliases(payload: dict) -> None:
        await conversation.fill_aliases(payload["contractor_id"])

    return {WA_INBOUND: wa_inbound, WA_STATUS: wa_status, QUOTE_NUDGE: quote_nudge, PAYMENT_REMINDER: payment_reminder,
            QUOTE_EXPIRE: quote_expire, RATE_ALIASES: rate_aliases}


def build_worker(conversation: Conversation) -> Worker:
    return Worker(build_handlers(conversation), concurrency=settings.worker_concurrency)


async def _main() -> None:
    from app.db import init_db
    from app.main import build_conversation
    from app.observability import init_observability

    init_observability("worker")
    init_db()
    worker = build_worker(build_conversation())
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, worker.stop)
        except NotImplementedError:  # Windows
            pass
    await worker.run_forever()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    try:
        asyncio.run(_main())
    except KeyboardInterrupt:
        pass
