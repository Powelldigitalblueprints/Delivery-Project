"""Long-running Web Push outbox worker entry point.

DB-driven like the SMS/dispatch workers. Polls every second by
default because rider offers expire in 25 seconds; a push that
cannot be sent inside its TTL is expired, never sent late.
Fail-closed: raises at startup when VAPID env is unset, so the
in-process runner only starts this loop when configured.
"""

import logging
import threading
import time

from app.core.config import get_settings
from app.core.database import get_session_factory
from app.modules.push.service import PyWebPushSender, deliver_one_push, push_configured

logger = logging.getLogger(__name__)


def _wait(seconds: float, stop_event: threading.Event | None) -> None:
    if stop_event is None:
        time.sleep(seconds)
    else:
        stop_event.wait(seconds)


def run_forever(
    poll_seconds: float = 1.0, stop_event: threading.Event | None = None
) -> None:
    """Continuously deliver queued pushes until the process is stopped."""
    if stop_event is not None and stop_event.is_set():
        return
    settings = get_settings()
    if not push_configured(settings):
        raise RuntimeError(
            "VAPID_PUBLIC_KEY, VAPID_PRIVATE_KEY and VAPID_SUBJECT must "
            "be configured for the push worker"
        )
    sender = PyWebPushSender(settings)
    session_factory = get_session_factory()
    while stop_event is None or not stop_event.is_set():
        try:
            with session_factory() as db:
                processed = deliver_one_push(db, sender=sender)
            if not processed:
                _wait(poll_seconds, stop_event)
        except Exception:
            logger.exception("Push worker iteration failed")
            _wait(max(poll_seconds, 2.0), stop_event)


if __name__ == "__main__":
    logging.basicConfig(level=get_settings().log_level)
    run_forever()
