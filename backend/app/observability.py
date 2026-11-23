"""Error reporting. Sentry is optional: without SENTRY_DSN this is a no-op.

Sentry's default logging integration turns `log.error(...)` / `log.exception(...)` into events, which
covers dead jobs (app.jobs) and the conversation's catch-all handler without extra calls.
"""

import logging

from app.config import settings

log = logging.getLogger(__name__)
_done = False


def _scrub(event, hint):
    """Never ship customer data to a third party: drop request bodies (webhook payloads carry
    phone numbers and messages) and local variables."""
    request = event.get("request") or {}
    request.pop("data", None)
    request.pop("cookies", None)
    for exc in (event.get("exception") or {}).get("values", []):
        for frame in (exc.get("stacktrace") or {}).get("frames", []):
            frame.pop("vars", None)
    return event


def init_observability(component: str) -> None:
    global _done
    if _done or not settings.sentry_dsn:
        return
    import sentry_sdk

    sentry_sdk.init(
        dsn=settings.sentry_dsn,
        environment=settings.environment,
        server_name=component,
        send_default_pii=False,
        include_local_variables=False,
        traces_sample_rate=0.0,
        before_send=_scrub,
    )
    sentry_sdk.set_tag("component", component)
    _done = True
    log.info("Sentry enabled (%s, %s)", component, settings.environment)
