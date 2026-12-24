"""Environment-backed configuration for the separate collector process."""

import os
from dataclasses import dataclass

from dotenv import load_dotenv

from core.paper_trading.paths import resolve_db_path


REPOSITORY_ROOT = os.path.dirname(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
)


@dataclass(frozen=True)
class PaperTradingConfig:
    finnhub_api_key: str
    db_path: str
    starting_cash: float = 1000.0

    @classmethod
    def from_env(cls) -> "PaperTradingConfig":
        # Match web/config.py's repository-local environment file. Existing process
        # variables intentionally take precedence, and values are never logged.
        load_dotenv(os.path.join(REPOSITORY_ROOT, "config", ".env"), override=False)
        return cls(
            finnhub_api_key=os.getenv("FINNHUB_API_KEY", ""),
            db_path=resolve_db_path(),
            starting_cash=1000.0,
        )
