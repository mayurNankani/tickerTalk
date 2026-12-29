"""Named paper-trading strategy profiles for side-by-side threshold comparison."""

from __future__ import annotations

from dataclasses import dataclass

from core.paper_trading import constants as c

DEFAULT_PROFILE_ID = "075"
MOMENTUM_ONLY_BASE_VERSION = "momentum-only-15m-one-day-v1"


@dataclass(frozen=True)
class TradingProfile:
    profile_id: str
    label: str
    short_label: str
    min_return_30m: float
    strategy_version: str
    momentum_only_version: str
    db_suffix: str | None = None

    def to_dict(self) -> dict:
        return {
            "id": self.profile_id,
            "label": self.label,
            "short_label": self.short_label,
            "min_return_30m": self.min_return_30m,
            "strategy_version": self.strategy_version,
        }


PROFILES: tuple[TradingProfile, ...] = (
    TradingProfile(
        profile_id="025",
        label="0.25% move",
        short_label="0.25%",
        min_return_30m=0.0025,
        strategy_version=f"{c.STRATEGY_VERSION}-25bps",
        momentum_only_version=f"{MOMENTUM_ONLY_BASE_VERSION}-25bps",
        db_suffix="_025",
    ),
    TradingProfile(
        profile_id="050",
        label="0.50% move",
        short_label="0.50%",
        min_return_30m=0.0050,
        strategy_version=f"{c.STRATEGY_VERSION}-50bps",
        momentum_only_version=f"{MOMENTUM_ONLY_BASE_VERSION}-50bps",
        db_suffix="_050",
    ),
    TradingProfile(
        profile_id="075",
        label="0.75% move",
        short_label="0.75%",
        min_return_30m=c.MIN_RETURN_30M,
        strategy_version=c.STRATEGY_VERSION,
        momentum_only_version=MOMENTUM_ONLY_BASE_VERSION,
        db_suffix=None,
    ),
)

PROFILES_BY_ID: dict[str, TradingProfile] = {p.profile_id: p for p in PROFILES}


def get_profile(profile_id: str | None = None) -> TradingProfile:
    """Return a known TradingProfile; default to DEFAULT_PROFILE_ID when omitted."""
    if profile_id is None or not str(profile_id).strip():
        return PROFILES_BY_ID[DEFAULT_PROFILE_ID]
    key = str(profile_id).strip().lower()
    if key not in PROFILES_BY_ID:
        allowed = ", ".join(p.profile_id for p in PROFILES)
        raise ValueError(f"Unknown paper-trading profile '{profile_id}'. Choose one of: {allowed}.")
    return PROFILES_BY_ID[key]
