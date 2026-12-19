"""Long-running notification outbox worker entry point."""

import logging
import time

from app.core.config import get_settings
from app.core.database import get_session_factory
from app.modules.identity.notifications import deliver_one_notification
from app.modules.identity.providers import get_sms_sender

logger = logging.getLogger(__name__)


def run_forever(poll_seconds: float = 1.0) -> None:
    """Continuously deliver queued SMS messages until the process is stopped."""
    settings = get_settings()
    if not settings.notification_encryption_key:
        raise RuntimeError("NOTIFICATION_ENCRYPTION_KEY must be configured for the worker")
    sender = get_sms_sender()
    session_factory = get_session_factory()
    while True:
        try:
            with session_factory() as db:
                processed = deliver_one_notification(
                    db,
                    sender=sender,
                    encryption_key=settings.notification_encryption_key,
                )
            if not processed:
                time.sleep(poll_seconds)
        except Exception:
            logger.exception("Notification worker iteration failed")
            time.sleep(max(poll_seconds, 2.0))


if __name__ == "__main__":
    logging.basicConfig(level=get_settings().log_level)
    run_forever()
