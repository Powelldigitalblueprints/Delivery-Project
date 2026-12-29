"""Run the background loops as threads inside the API process.

Free-pilot only (Abdul, 2026-12-24): Render's free plan has no worker
or cron service, so dispatch sweep, SMS outbox and the Bachs
reconciler ride inside the single free web instance. They pause
whenever that instance sleeps (15 min idle) and resume on wake —
acceptable for a controlled pilot, not for production.

Guard rails:
- Off unless RUN_WORKERS_IN_PROCESS=true (see Settings).
- A process-wide lock/flag makes a second start a no-op, so a
  lifespan re-entry can never double-run the loops in one process.
- Assumes exactly ONE API instance. Render free enforces one; never
  enable this with scaled instances or alongside the paid worker
  service, or sweeps/SMS/reconciles would run concurrently.
- The SMS loop is skipped (loudly) when NOTIFICATION_ENCRYPTION_KEY
  is unset instead of crash-looping the API.
"""

import logging
import threading
from collections.abc import Callable

from app.core.config import get_settings
from app.workers import (
    dispatch_worker,
    notification_worker,
    payment_reconciler_worker,
    push_worker,
)

logger = logging.getLogger(__name__)

Runner = Callable[[threading.Event], None]

_lock = threading.Lock()
_stop_event: threading.Event | None = None
_threads: list[threading.Thread] = []


def _default_runners() -> dict[str, Runner]:
    runners: dict[str, Runner] = {
        "dispatch": lambda stop: dispatch_worker.run_forever(stop_event=stop),
        "payment-reconciler": lambda stop: payment_reconciler_worker.run_forever(
            stop_event=stop
        ),
    }
    if get_settings().notification_encryption_key:
        runners["notification"] = lambda stop: notification_worker.run_forever(
            stop_event=stop
        )
    else:
        logger.warning(
            "NOTIFICATION_ENCRYPTION_KEY unset: SMS outbox loop NOT started "
            "in-process; queued SMS will not send until it is configured."
        )
    if get_settings().web_push_enabled or get_settings().fcm_enabled:
        runners["push"] = lambda stop: push_worker.run_forever(stop_event=stop)
    else:
        logger.warning(
            "VAPID and FCM env unset: push loop NOT started in-process; "
            "push notifications stay disabled until VAPID_* or "
            "FCM_PROJECT_ID + FCM_SERVICE_ACCOUNT_JSON are configured."
        )
    return runners


def start_in_process_workers(runners: dict[str, Runner] | None = None) -> bool:
    """Start worker threads once. Returns False if already running."""
    global _stop_event, _threads
    with _lock:
        if _threads and any(t.is_alive() for t in _threads):
            logger.warning("In-process workers already running; second start ignored.")
            return False
        _stop_event = threading.Event()
        stop = _stop_event
        _threads = [
            threading.Thread(target=runner, args=(stop,), name=f"yenkopa-{name}", daemon=True)
            for name, runner in (runners or _default_runners()).items()
        ]
        for thread in _threads:
            thread.start()
        logger.info("In-process workers started: %s", [t.name for t in _threads])
        return True


def stop_in_process_workers(timeout: float = 5.0) -> None:
    """Signal loops to stop and join briefly (daemon threads regardless)."""
    global _stop_event, _threads
    with _lock:
        stop, threads = _stop_event, _threads
        _stop_event, _threads = None, []
    if stop is not None:
        stop.set()
    for thread in threads:
        thread.join(timeout=timeout)


def workers_running() -> bool:
    return bool(_threads) and any(t.is_alive() for t in _threads)
