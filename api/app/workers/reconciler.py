"""Polls adapters and applies SPEC.md section 8 events. Runs as a thread inside the API for local development; in
production run `python -m app.workers.reconciler` as its own process."""
import logging
import threading
import time

from ..adapters.billing import get_billing
from ..adapters.evaluation import get_eval
from ..adapters.metering import get_metering
from ..adapters.registry import get_registry
from ..adapters.training import get_training
from .. import products
from ..db import SessionLocal
from ..services import evaluation, ledger, training

log = logging.getLogger("reconciler")


def run_once() -> int:
    with SessionLocal() as db:
        done = training.reconcile_all(db, get_training(), get_registry(), get_eval())
        done += evaluation.reconcile_all(db, get_eval())
        ledger.maybe_run(db, get_metering(), get_billing(), time.time())   # usage ledger and billing copies (5a)
        products.reconcile_all(db)                                          # product packages' periodic work (SPEC 18)
        return done


def loop(interval: float, stop: threading.Event) -> None:
    while not stop.wait(interval):
        try:
            run_once()
        except Exception:  # keep the loop alive; the next pass retries
            log.exception("reconciler pass failed")


def start(interval: float) -> tuple[threading.Thread, threading.Event]:
    stop = threading.Event()
    thread = threading.Thread(target=loop, args=(interval, stop), name="reconciler", daemon=True)
    thread.start()
    return thread, stop


if __name__ == "__main__":
    from .. import config
    while True:
        run_once()
        time.sleep(config.RECONCILE_INTERVAL or 2)
