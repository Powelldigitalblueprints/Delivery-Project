"""Free-pilot in-process workers + startup toggles (2026-12-24)."""

import threading
import time

from app.core.config import Settings
from app.workers import in_process


def teardown_function() -> None:
    in_process.stop_in_process_workers(timeout=1.0)


def test_free_pilot_toggles_default_off() -> None:
    settings = Settings(_env_file=None)
    assert settings.run_workers_in_process is False
    assert settings.run_migrations_on_startup is False


def test_start_stop_and_single_instance_guard() -> None:
    started: list[str] = []

    def fake_loop(stop: threading.Event) -> None:
        started.append("ran")
        stop.wait(10)

    assert in_process.start_in_process_workers({"fake": fake_loop}) is True
    assert in_process.workers_running() is True
    # Second start in the same process is a no-op (guard).
    assert in_process.start_in_process_workers({"fake": fake_loop}) is False
    time.sleep(0.05)
    assert started == ["ran"]

    in_process.stop_in_process_workers(timeout=2.0)
    assert in_process.workers_running() is False

    # Restart after a clean stop works (lifespan re-entry).
    assert in_process.start_in_process_workers({"fake": fake_loop}) is True
    in_process.stop_in_process_workers(timeout=2.0)


def test_worker_loops_honour_stop_event() -> None:
    from app.workers import dispatch_worker, notification_worker, payment_reconciler_worker

    for module in (dispatch_worker, notification_worker, payment_reconciler_worker):
        stop = threading.Event()
        stop.set()
        # Pre-set stop: loop body never runs, returns immediately even
        # without DB/keys configured.
        module.run_forever(stop_event=stop)
