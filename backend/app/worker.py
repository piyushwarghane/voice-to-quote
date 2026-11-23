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
from app.jobs import Handler, Worker

log = logging.getLogger(__name__)

WA_INBOUND = "wa_inbound"
WA_STATUS = "wa_status"


def build_handlers(conversation: Conversation) -> dict[str, Handler]:
    async def wa_inbound(payload: dict) -> None:
        await conversation.handle(Inbound(**payload))

    async def wa_status(payload: dict) -> None:
        await conversation.handle_status(StatusUpdate(**payload))

    return {WA_INBOUND: wa_inbound, WA_STATUS: wa_status}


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
