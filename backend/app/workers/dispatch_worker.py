"""Long-running dispatch sweep worker entry point (slice 4).

DB-driven like the notification outbox worker: no Redis in v1. Each pass
expires stale offers, cascades sequential offers to the next candidate,
and expires searches past the D5 10-minute no-rider timeout.
"""

import logging
import time

from app.core.config import get_settings
from app.core.database import get_session_factory
from app.modules.dispatch.service import DispatchConfig, sweep

logger = logging.getLogger(__name__)


def run_forever(poll_seconds: float = 2.0) -> None:
    """Continuously run dispatch sweeps until the process is stopped."""
    settings = get_settings()
    config = DispatchConfig.from_settings(settings)
    session_factory = get_session_factory()
    while True:
        try:
            with session_factory() as db:
                counts = sweep(
                    db,
                    config=config,
                    sms_encryption_key=settings.notification_encryption_key,
                )
                db.commit()
            if counts["offered"] or counts["expired_no_rider"] or counts["cancelled"]:
                logger.info("Dispatch sweep: %s", counts)
            else:
                time.sleep(poll_seconds)
        except Exception:
            logger.exception("Dispatch worker iteration failed")
            time.sleep(max(poll_seconds, 2.0))


if __name__ == "__main__":
    logging.basicConfig(level=get_settings().log_level)
    run_forever()
