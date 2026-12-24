"""Long-running notification outbox worker entry point."""

import logging
import threading
import time

from app.core.config import get_settings
from app.core.database import get_session_factory
from app.modules.identity.notifications import deliver_one_notification
from app.modules.identity.providers import get_sms_sender

logger = logging.getLogger(__name__)


def _wait(seconds: float, stop_event: threading.Event | None) -> None:
    if stop_event is None:
        time.sleep(seconds)
    else:
        stop_event.wait(seconds)


def run_forever(poll_seconds: float = 1.0, stop_event: threading.Event | None = None) -> None:
    """Continuously deliver queued SMS messages until the process is stopped."""
    if stop_event is not None and stop_event.is_set():
        return
    settings = get_settings()
    if not settings.notification_encryption_key:
        raise RuntimeError("NOTIFICATION_ENCRYPTION_KEY must be configured for the worker")
    sender = get_sms_sender()
    session_factory = get_session_factory()
    while stop_event is None or not stop_event.is_set():
        try:
            with session_factory() as db:
                processed = deliver_one_notification(
                    db,
                    sender=sender,
                    encryption_key=settings.notification_encryption_key,
                )
            if not processed:
                _wait(poll_seconds, stop_event)
        except Exception:
            logger.exception("Notification worker iteration failed")
            _wait(max(poll_seconds, 2.0), stop_event)


if __name__ == "__main__":
    logging.basicConfig(level=get_settings().log_level)
    run_forever()
