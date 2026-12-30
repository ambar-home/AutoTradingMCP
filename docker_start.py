"""Supervise the Gradio UI and one paper scheduler in a single container."""
import os
from pathlib import Path
import signal
import subprocess
import sys
import time
from urllib.error import URLError
from urllib.request import urlopen

from dotenv import load_dotenv
from filelock import FileLock, Timeout

APP = Path(__file__).resolve().parent


def stop(_signal, _frame):
    raise SystemExit(0)


def wait_for_dashboard(ui):
    deadline = time.monotonic() + 90
    while time.monotonic() < deadline and ui.poll() is None:
        try:
            with urlopen("http://127.0.0.1:7860/config", timeout=2) as response:
                if response.status == 200:
                    return
        except (URLError, TimeoutError):
            pass
        time.sleep(0.5)
    raise SystemExit("Dashboard failed to start. Check the dashboard logs.")


def run():
    children = []
    try:
        for script in ("app.py", "trading_floor.py"):
            print(f"Starting {script}", flush=True)
            process = subprocess.Popen([sys.executable, str(APP / script)])
            children.append(process)
            if script == "app.py":
                wait_for_dashboard(process)

        while True:
            for child in children:
                if child.poll() is not None:
                    raise SystemExit(f"{child.args[-1]} exited with status {child.returncode}")
            time.sleep(1)
    finally:
        for child in children:
            if child.poll() is None:
                child.send_signal(signal.SIGINT)
        for child in children:
            try:
                child.wait(timeout=10)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    load_dotenv(APP / ".env", override=True)
    if int(os.getenv("RUN_EVERY_N_MINUTES", "60")) < 1:
        raise SystemExit("RUN_EVERY_N_MINUTES must be a positive integer.")
    Path("memory").mkdir(exist_ok=True)
    try:
        with FileLock(".paper-scheduler.lock", timeout=0):
            from accounts import sync_starting_balances

            try:
                updated = sync_starting_balances()
            except ValueError as error:
                raise SystemExit(f"Cannot apply paper starting capital. {error}") from None
            if updated:
                print(f"Applied .env starting capital to {updated} existing paper account(s).", flush=True)
            run()
    except Timeout:
        raise SystemExit("Another container is already using this paper ledger.") from None
