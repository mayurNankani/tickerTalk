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


def resolve_profile_db_path(profile_id: str | None = None, base_path: str | None = None) -> str:
    """Resolve the SQLite file path for a named trading profile.

    The default profile (075) uses the base path unchanged; sibling profiles insert
    their suffix before the file extension (e.g. ``paper_trading_v3_025.sqlite3``).
    """
    from core.paper_trading.profiles import get_profile

    profile = get_profile(profile_id)
    resolved = resolve_db_path(base_path)
    if not profile.db_suffix:
        return resolved
    root, ext = os.path.splitext(resolved)
    return f"{root}{profile.db_suffix}{ext}"
