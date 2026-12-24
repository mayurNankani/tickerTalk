"""Start the local web app and its independent paper collector together."""

from __future__ import annotations

import argparse
import json
import os
import signal
import socket
import subprocess
import sys
import threading
import time
from urllib.error import HTTPError, URLError
from urllib.request import urlopen

HOST = "127.0.0.1"
PORT = 5001
STARTUP_TIMEOUT = 120
POLL_INTERVAL = 0.25
SHUTDOWN_TIMEOUT = 10
_TRUTHY = frozenset({"1", "true", "yes", "on"})


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="scripts.run_local",
        description="Start the local TickerTalk web app and TickerTradeLab collector together.",
    )
    reload_group = parser.add_mutually_exclusive_group()
    reload_group.add_argument(
        "--reload",
        dest="reload",
        action="store_true",
        default=None,
        help="Enable Flask auto-reload for the web app (collector stays unaffected).",
    )
    reload_group.add_argument(
        "--no-reload",
        dest="reload",
        action="store_false",
        help="Disable Flask auto-reload for the web app (default).",
    )
    return parser.parse_args([] if argv is None else argv)


def _web_reload_enabled(args: argparse.Namespace) -> bool:
    if args.reload is not None:
        return bool(args.reload)
    return os.getenv("TICKERTALK_WEB_RELOAD", "").strip().lower() in _TRUTHY


def _check_port() -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        try:
            probe.bind((HOST, PORT))
        except OSError as exc:
            raise RuntimeError(
                f"Port {PORT} is unavailable. Stop the existing web app before starting both services."
            ) from exc


def _wait_for_web(web: subprocess.Popen, stop: threading.Event) -> None:
    deadline = time.monotonic() + STARTUP_TIMEOUT
    url = f"http://{HOST}:{PORT}/api/paper-trading"
    while not stop.is_set() and time.monotonic() < deadline:
        if web.poll() is not None:
            raise RuntimeError(f"Web app exited during startup (exit code {web.returncode}).")
        try:
            with urlopen(url, timeout=1) as response:
                try:
                    body = json.load(response)
                except (ValueError, UnicodeError) as exc:
                    raise RuntimeError("The web app returned invalid paper-trading data.") from exc
            if not isinstance(body, dict) or "account" not in body or "data" not in body:
                raise RuntimeError("The web app returned an unexpected paper-trading response.")
            return
        except HTTPError as exc:
            raise RuntimeError(
                f"Paper-trading API returned HTTP {exc.code}; check the web app output."
            ) from exc
        except (URLError, TimeoutError, ConnectionError):
            stop.wait(POLL_INTERVAL)
    if not stop.is_set():
        raise RuntimeError("Web app did not become ready in time; check the web app output.")


def _stop_process(
    process: subprocess.Popen | None, name: str, *, process_group: bool = False
) -> None:
    if process is None or process.poll() is not None:
        return
    print(f"Stopping {name}...", flush=True)
    try:
        if process_group and os.name == "posix":
            try:
                os.killpg(process.pid, signal.SIGTERM)
            except (ProcessLookupError, PermissionError, OSError):
                process.terminate()
        else:
            process.terminate()
    except ProcessLookupError:
        process.wait()
        return
    try:
        process.wait(timeout=SHUTDOWN_TIMEOUT)
    except subprocess.TimeoutExpired:
        print(f"{name} did not stop in time; forcing it to exit.", file=sys.stderr, flush=True)
        try:
            if process_group and os.name == "posix":
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except (ProcessLookupError, PermissionError, OSError):
                    process.kill()
            else:
                process.kill()
        except ProcessLookupError:
            pass
        process.wait()


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    web_reload = _web_reload_enabled(args)
    web_process_group = web_reload and os.name == "posix"
    stop = threading.Event()
    web = collector = None

    def request_stop(_signum, _frame):
        stop.set()

    signals = [signal.SIGINT, signal.SIGTERM]
    if hasattr(signal, "SIGHUP"):
        signals.append(signal.SIGHUP)
    previous_handlers = {
        sig: signal.signal(sig, request_stop) for sig in signals
    }
    try:
        _check_port()
        if web_reload:
            print("Starting TickerTalk web app (auto-reload enabled)...", flush=True)
        else:
            print("Starting TickerTalk web app...", flush=True)
        web_cmd = [
            sys.executable, "-m", "flask", "--app", "wsgi:app", "run",
            "--host", HOST, "--port", str(PORT),
            "--reload" if web_reload else "--no-reload",
        ]
        if web_process_group:
            web = subprocess.Popen(web_cmd, start_new_session=True)
        else:
            web = subprocess.Popen(web_cmd)
        _wait_for_web(web, stop)
        if stop.is_set():
            return 0
        print("Starting TickerTradeLab collector...", flush=True)
        collector = subprocess.Popen([sys.executable, "-m", "scripts.run_paper_trader"])
        reload_note = " Web auto-reload is active." if web_reload else ""
        print(
            f"Web app: http://{HOST}:{PORT}/  |  Paper trading: "
            f"http://{HOST}:{PORT}/paper-trading\n"
            f"The collector connects separately; check its feed status on the dashboard."
            f"{reload_note} Press Ctrl+C to stop both.",
            flush=True,
        )
        while not stop.wait(POLL_INTERVAL):
            for name, process in (("Web app", web), ("Collector", collector)):
                code = process.poll()
                if code is not None:
                    raise RuntimeError(f"{name} exited unexpectedly (exit code {code}).")
        return 0
    except (OSError, RuntimeError) as exc:
        print(f"Could not keep both services running: {exc}", file=sys.stderr, flush=True)
        return 1
    finally:
        _stop_process(collector, "collector")
        _stop_process(web, "web app", process_group=web_process_group)
        for sig, previous in previous_handlers.items():
            signal.signal(sig, previous)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
