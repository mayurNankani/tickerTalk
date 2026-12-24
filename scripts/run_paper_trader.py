"""Run the independent paper-trading collector/strategy process.

The Flask application never starts this worker. Run it separately with:
    python -m scripts.run_paper_trader
"""

from __future__ import annotations

import logging
import os
import signal
import sqlite3
import sys

from dotenv import load_dotenv

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
load_dotenv(os.path.join(ROOT, "config", ".env"), override=False)

from application.paper_trading.config import PaperTradingConfig
from application.paper_trading.worker import PaperTradingWorker
from adapters.paper_trading.sqlite_repository import (
    PaperTradingError,
    PaperTradingRepository,
)


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    try:
        config = PaperTradingConfig.from_env()
        repository = PaperTradingRepository(config.db_path, config.starting_cash)
    except PaperTradingError as exc:
        print(f"[paper-trading] {exc}", file=sys.stderr)
        return 1
    except (OSError, sqlite3.Error) as exc:
        print(
            "[paper-trading] Could not initialize the SQLite database. Check "
            "PAPER_TRADING_DB_PATH, directory permissions, and available disk space. "
            f"Details: {exc}",
            file=sys.stderr,
        )
        return 1
    worker = PaperTradingWorker(repository, config.finnhub_api_key)
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: worker.stop())
    if hasattr(signal, "SIGHUP"):
        signal.signal(signal.SIGHUP, lambda *_: worker.stop())
    try:
        worker.run()
    except RuntimeError as exc:
        print(f"[paper-trading] {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
