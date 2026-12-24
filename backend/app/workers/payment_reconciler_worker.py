"""Pending-only Bachs payment reconciler worker (F5).

Polls only unpaid Bachs intents, with a slow cadence and a hard stop
for the pass on Bachs 403/429. Scheduling/deployment is a later step;
nothing here runs until a worker process is started.
"""

import logging
import threading
import time

from app.core.config import get_settings
from app.core.database import get_session_factory
from app.modules.money.config import MoneyConfig
from app.modules.money.service import reconcile_pending_payments

logger = logging.getLogger(__name__)


def _wait(seconds: float, stop_event: threading.Event | None) -> None:
    if stop_event is None:
        time.sleep(seconds)
    else:
        stop_event.wait(seconds)


def run_once() -> dict:
    settings = get_settings()
    config = MoneyConfig.from_settings(settings)
    with get_session_factory()() as db:
        result = reconcile_pending_payments(db, config=config)
        db.commit()
    return result


def run_forever(poll_seconds: float = 120.0, stop_event: threading.Event | None = None) -> None:
    while stop_event is None or not stop_event.is_set():
        try:
            result = run_once()
            if result["captured"] or result["stopped"]:
                logger.info("Payment reconcile: %s", result)
            _wait(600.0 if result["stopped"] else poll_seconds, stop_event)
        except Exception:
            logger.exception("Payment reconciler iteration failed")
            _wait(max(poll_seconds, 120.0), stop_event)


if __name__ == "__main__":
    logging.basicConfig(level=get_settings().log_level)
    run_forever()
