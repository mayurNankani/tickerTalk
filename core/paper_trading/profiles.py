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
    strategy_kind: str = "momentum"
    entry_start_time: tuple[int, int] = (c.FIRST_ENTRY_HOUR, c.FIRST_ENTRY_MINUTE)
    entry_end_time: tuple[int, int] | None = None
    min_breadth_above_vwap: float = c.MIN_BREADTH_ABOVE_VWAP
    max_positions: int = c.MAX_POSITIONS
    max_new_entries_per_day: int = c.MAX_NEW_ENTRIES_PER_DAY
    max_position_stop_risk_fraction: float = c.MAX_POSITION_STOP_RISK_FRACTION
    max_sector_equity_fraction: float = c.MAX_SECTOR_EQUITY_FRACTION
    stop_volatility_multiple: float = c.STOP_VOLATILITY_MULTIPLE
    stop_min_fraction: float = c.STOP_MIN_FRACTION
    stop_max_fraction: float = c.STOP_MAX_FRACTION
    min_hold_minutes: int = c.MIN_HOLD_MINUTES
    exit_vwap_discount: float = c.EXIT_VWAP_DISCOUNT
    exit_confirmation_minutes: int = c.EXIT_CONFIRMATION_MINUTES
    enable_vwap_breakdown: bool = True
    profit_target_vwap_ratio: float | None = None
    max_hold_minutes: int | None = None

    def to_dict(self) -> dict:
        return {
            "id": self.profile_id,
            "label": self.label,
            "short_label": self.short_label,
            "min_return_30m": self.min_return_30m,
            "strategy_version": self.strategy_version,
            "strategy_kind": self.strategy_kind,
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
    TradingProfile(
        profile_id="vwap_pullback",
        label="VWAP Pullback",
        short_label="Pullback",
        min_return_30m=0.0,
        strategy_version="vwap-pullback-v1",
        momentum_only_version="vwap-pullback-v1",
        db_suffix="_vwap_pullback",
        strategy_kind="vwap_pullback",
        entry_start_time=(10, 15),
        entry_end_time=(14, 45),
        min_breadth_above_vwap=0.45,
        stop_volatility_multiple=1.5,
        stop_min_fraction=0.0075,
        stop_max_fraction=0.0175,
        min_hold_minutes=30,
        exit_vwap_discount=0.0025,
        exit_confirmation_minutes=3,
    ),
    TradingProfile(
        profile_id="orb_rvol",
        label="ORB + RVOL",
        short_label="ORB",
        min_return_30m=0.0,
        strategy_version="orb-rvol-v1",
        momentum_only_version="orb-rvol-v1",
        db_suffix="_orb_rvol",
        strategy_kind="orb_rvol",
        entry_start_time=(10, 0),
        entry_end_time=(12, 0),
        min_breadth_above_vwap=0.40,
        max_positions=3,
        max_new_entries_per_day=3,
        stop_min_fraction=0.0075,
        stop_max_fraction=0.025,
        min_hold_minutes=45,
        exit_vwap_discount=0.002,
        exit_confirmation_minutes=3,
    ),
    TradingProfile(
        profile_id="vwap_reversion",
        label="VWAP Reversion",
        short_label="Reversion",
        min_return_30m=0.0,
        strategy_version="vwap-reversion-v1",
        momentum_only_version="vwap-reversion-v1",
        db_suffix="_vwap_reversion",
        strategy_kind="vwap_reversion",
        entry_start_time=(10, 30),
        entry_end_time=(14, 30),
        min_breadth_above_vwap=0.10,
        max_positions=3,
        max_position_stop_risk_fraction=0.0015,
        max_sector_equity_fraction=0.30,
        stop_volatility_multiple=1.75,
        stop_min_fraction=0.01,
        stop_max_fraction=0.02,
        enable_vwap_breakdown=False,
        profit_target_vwap_ratio=0.999,
        max_hold_minutes=120,
    ),
    TradingProfile(
        profile_id="defensive_rs",
        label="Defensive RS",
        short_label="Def RS",
        min_return_30m=0.0,
        strategy_version="defensive-rs-v1",
        momentum_only_version="defensive-rs-v1",
        db_suffix="_defensive_rs",
        strategy_kind="defensive_rs",
        entry_start_time=(10, 30),
        entry_end_time=(14, 30),
        min_breadth_above_vwap=0.25,
        stop_volatility_multiple=1.75,
        stop_min_fraction=0.0075,
        stop_max_fraction=0.0175,
        min_hold_minutes=90,
        exit_vwap_discount=0.002,
        exit_confirmation_minutes=5,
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
