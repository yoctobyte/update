"""Scheduler entry point: runs the APScheduler background jobs, serves no HTTP.

Production runs this as its own process (lokaalnieuws-scheduler.service) while
gunicorn runs with SCHEDULER=off, so fetching, LLM and embedding work can never
slow down or block web requests.

TOWN / ADMIN_PASSWORD_HASH are taken from the environment, or from towns.json
when it lists exactly one town.
"""
import json
import logging
import os
import signal
import sys
import threading
from pathlib import Path

os.environ["SCHEDULER"] = "on"
os.environ.setdefault("FLASK_DEBUG", "0")

if not os.environ.get("TOWN"):
    towns = json.loads((Path(__file__).parent / "towns.json").read_text())
    if len(towns) != 1:
        sys.exit("towns.json lists several towns: set TOWN (and ADMIN_PASSWORD_HASH)")
    os.environ["TOWN"] = towns[0]["town"]
    os.environ.setdefault("ADMIN_PASSWORD_HASH", towns[0].get("password_hash", ""))

# Same logging setup as wsgi.py
_verbose = os.environ.get("VERBOSE", "1") == "1"
logging.basicConfig(
    level=logging.INFO if _verbose else logging.WARNING,
    format="%(asctime)s [%(levelname)-8s] %(name)s: %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logging.getLogger("apscheduler.executors").setLevel(logging.INFO)
logging.getLogger("apscheduler.scheduler").setLevel(logging.INFO)
logging.getLogger("apscheduler.threadpool").setLevel(logging.WARNING)

from app import create_app  # noqa: E402  (starts the scheduler)
from app.extensions import scheduler  # noqa: E402

app = create_app()

_stop = threading.Event()
signal.signal(signal.SIGTERM, lambda *_: _stop.set())
signal.signal(signal.SIGINT, lambda *_: _stop.set())
logging.getLogger(__name__).info("Scheduler process running (TOWN=%s)", os.environ["TOWN"])
_stop.wait()
logging.getLogger(__name__).info("Scheduler process stopping")
try:
    scheduler.shutdown(wait=False)
except Exception:
    pass
