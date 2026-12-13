"""Run API and Celery processes together on Render's single free web instance.

This is only a no-cost pilot arrangement. Render can suspend the instance while
idle, and the free Key Value queue is volatile, so it does not provide reliable
background processing for operational use.
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time

children: list[subprocess.Popen[bytes]] = []
shutdown_requested = False


def request_shutdown(signum: int, _frame: object) -> None:
    """Forward Render's shutdown request to every managed process."""
    del signum
    global shutdown_requested
    shutdown_requested = True


def stop_children() -> None:
    """Stop worker, scheduler, and web process cleanly before the container exits."""
    for child in children:
        if child.poll() is None:
            child.terminate()
    for child in children:
        if child.poll() is None:
            try:
                child.wait(timeout=10)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()


def start_process(command: list[str]) -> subprocess.Popen[bytes]:
    """Start one service process while keeping its output in Render's logs."""
    child = subprocess.Popen(command)
    children.append(child)
    return child


def main() -> int:
    signal.signal(signal.SIGTERM, request_shutdown)
    signal.signal(signal.SIGINT, request_shutdown)

    subprocess.run([sys.executable, "manage.py", "migrate", "--noinput"], check=True)
    subprocess.run([sys.executable, "manage.py", "bootstrap_admin"], check=True)

    start_process(
        [
            sys.executable,
            "-m",
            "celery",
            "-A",
            "config.celery:app",
            "worker",
            "--pool=solo",
            "--concurrency=1",
            "--without-gossip",
            "--without-mingle",
            "--without-heartbeat",
            "--loglevel=INFO",
        ]
    )
    start_process(
        [
            sys.executable,
            "-m",
            "celery",
            "-A",
            "config.celery:app",
            "beat",
            "--schedule=/tmp/pedago-celerybeat-schedule",
            "--loglevel=INFO",
        ]
    )
    port = os.environ.get("PORT", "10000")
    start_process(
        [
            sys.executable,
            "-m",
            "gunicorn",
            "config.wsgi:application",
            "--bind",
            f"0.0.0.0:{port}",
            "--workers=1",
            "--threads=2",
            "--timeout=120",
            "--access-logfile=-",
            "--error-logfile=-",
        ]
    )

    try:
        while not shutdown_requested:
            failed = next((child for child in children if child.poll() is not None), None)
            if failed is not None:
                return failed.returncode or 1
            time.sleep(0.5)
    finally:
        stop_children()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
