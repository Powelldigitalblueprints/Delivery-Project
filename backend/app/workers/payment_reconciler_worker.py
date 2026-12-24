"""Pending-only Bachs payment reconciler worker (F5).

Polls only unpaid Bachs intents, with a slow cadence and a hard stop
for the pass on Bachs 403/429. Scheduling/deployment is a later step;
nothing here runs until a worker process is started.
"""

import logging
import time

from app.core.config import get_settings
from app.core.database import get_session_factory
from app.modules.money.config import MoneyConfig
from app.modules.money.service import reconcile_pending_payments

logger = logging.getLogger(__name__)


def run_once() -> dict:
    settings = get_settings()
    config = MoneyConfig.from_settings(settings)
    with get_session_factory()() as db:
        result = reconcile_pending_payments(db, config=config)
        db.commit()
    return result


def run_forever(poll_seconds: float = 120.0) -> None:
    while True:
        try:
            result = run_once()
            if result["captured"] or result["stopped"]:
                logger.info("Payment reconcile: %s", result)
            time.sleep(600.0 if result["stopped"] else poll_seconds)
        except Exception:
            logger.exception("Payment reconciler iteration failed")
            time.sleep(max(poll_seconds, 120.0))


if __name__ == "__main__":
    logging.basicConfig(level=get_settings().log_level)
    run_forever()
