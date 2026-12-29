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
from application.paper_trading.engine import PaperTradingEngine
from application.paper_trading.worker import PaperTradingWorker
from adapters.paper_trading.sqlite_repository import (
    PaperTradingError,
    PaperTradingRepository,
)
from core.paper_trading.paths import resolve_profile_db_path
from core.paper_trading.profiles import DEFAULT_PROFILE_ID, PROFILES
from core.paper_trading.shadow_rankers import default_shadow_rankers


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    try:
        config = PaperTradingConfig.from_env()
        repository = PaperTradingRepository(config.db_path, config.starting_cash)
        shadow_rankers = default_shadow_rankers()
        extra_engines = []
        for profile in PROFILES:
            if profile.profile_id == DEFAULT_PROFILE_ID:
                continue
            profile_db = resolve_profile_db_path(profile.profile_id, config.db_path)
            profile_repo = PaperTradingRepository(profile_db, config.starting_cash)
            extra_engines.append(
                PaperTradingEngine(
                    profile_repo,
                    shadow_rankers=shadow_rankers,
                    min_return_30m=profile.min_return_30m,
                    strategy_version=profile.strategy_version,
                    momentum_only_version=profile.momentum_only_version,
                )
            )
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
    worker = PaperTradingWorker(
        repository,
        config.finnhub_api_key,
        extra_engines=extra_engines,
    )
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
