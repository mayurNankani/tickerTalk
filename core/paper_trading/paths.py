"""Shared filesystem path rules for the standalone collector and web process."""

from __future__ import annotations

import os


def resolve_db_path(path: str | None = None) -> str:
    configured = path or os.getenv("PAPER_TRADING_DB_PATH")
    if not configured:
        configured = os.path.join(
            os.path.expanduser("~"), ".tickertalk", "paper_trading_v3.sqlite3"
        )
    configured = os.path.expanduser(configured)
    if not os.path.isabs(configured):
        repository_root = os.path.dirname(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        )
        configured = os.path.join(repository_root, configured)
    return os.path.abspath(os.path.expanduser(configured))
