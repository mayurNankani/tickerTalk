"""Tests for multi-profile paper trading (0.25%, 0.50%, 0.75% 30-minute move thresholds)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from flask import Flask

from adapters.paper_trading.sqlite_repository import PaperTradingRepository
from application.paper_trading.engine import PaperTradingEngine
from application.paper_trading.worker import PaperTradingWorker
from core.paper_trading.paths import resolve_profile_db_path
from core.paper_trading.profiles import DEFAULT_PROFILE_ID, PROFILES, get_profile
from core.paper_trading.universe import SEED_UNIVERSE


def _load_paper_routes():
    path = Path(__file__).parents[2] / "web" / "routes" / "paper_trading_routes.py"
    spec = spec_from_file_location("_paper_routes_profiles_test", path)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.init_paper_trading_routes

NY = ZoneInfo("America/New_York")


def _utc_ms(year: int, month: int, day: int, hour: int, minute: int, second: int = 10) -> int:
    dt = datetime(year, month, day, hour, minute, second, tzinfo=NY).astimezone(timezone.utc)
    return int(dt.timestamp() * 1000)


def test_profile_definitions_and_db_paths(tmp_path):
    base = str(tmp_path / "paper_trading_v3.sqlite3")
    assert [p.profile_id for p in PROFILES] == [
        "025",
        "050",
        "075",
        "vwap_pullback",
        "orb_rvol",
        "vwap_reversion",
        "defensive_rs",
    ]
    assert get_profile().profile_id == DEFAULT_PROFILE_ID
    assert resolve_profile_db_path("075", base) == base
    assert resolve_profile_db_path("050", base) == str(tmp_path / "paper_trading_v3_050.sqlite3")
    assert resolve_profile_db_path("025", base) == str(tmp_path / "paper_trading_v3_025.sqlite3")
    assert resolve_profile_db_path("vwap_pullback", base) == str(
        tmp_path / "paper_trading_v3_vwap_pullback.sqlite3"
    )
    assert resolve_profile_db_path("orb_rvol", base) == str(
        tmp_path / "paper_trading_v3_orb_rvol.sqlite3"
    )
    assert resolve_profile_db_path("vwap_reversion", base) == str(
        tmp_path / "paper_trading_v3_vwap_reversion.sqlite3"
    )
    assert resolve_profile_db_path("defensive_rs", base) == str(
        tmp_path / "paper_trading_v3_defensive_rs.sqlite3"
    )
    with pytest.raises(ValueError, match="Unknown paper-trading profile"):
        get_profile("999")


def test_worker_fans_out_ticks_and_applies_distinct_thresholds(tmp_path):
    clock = [datetime(2026, 12, 28, 9, 30, tzinfo=NY).astimezone(timezone.utc)]

    def now():
        return clock[0]

    base = str(tmp_path / "paper.sqlite3")
    repos = {
        p.profile_id: PaperTradingRepository(resolve_profile_db_path(p.profile_id, base), clock=now)
        for p in PROFILES
    }
    extra_engines = [
        PaperTradingEngine(
            repos[p.profile_id],
            shadow_rankers=(),
            profile=p,
        )
        for p in PROFILES
        if p.profile_id != DEFAULT_PROFILE_ID
    ]
    worker = PaperTradingWorker(
        repos[DEFAULT_PROFILE_ID],
        "test-key",
        shadow_rankers=(),
        extra_engines=extra_engines,
    )
    for engine in worker.engines:
        engine.start()

    # Feed 31 minutes (09:30 -> 10:00) where AAPL rises +0.60% (qualifies for 0.25% & 0.50%, NOT 0.75%),
    # MSFT rises +0.30% (qualifies ONLY for 0.25%), and all others stay slightly positive (+0.15%) for breadth.
    symbols = sorted(SEED_UNIVERSE)
    for offset in range(31):
        minute_dt = datetime(2026, 12, 28, 9, 30, 10, tzinfo=NY) + timedelta(minutes=offset)
        clock[0] = minute_dt.astimezone(timezone.utc)
        ts_ms = int(clock[0].timestamp() * 1000)
        frac = offset / 30.0
        for sym in symbols:
            if sym == "AAPL":
                price = 100.0 * (1.0 + 0.0060 * frac)
            elif sym == "MSFT":
                price = 100.0 * (1.0 + 0.0030 * frac)
            else:
                price = 100.0 * (1.0 + 0.0015 * frac)
            worker.enqueue_trade(sym, price, 100.0, ts_ms)
        worker.process_once()

    # Advance past 10:01:08 ET so the 10:00 check finalizes and runs on all 3 profiles.
    clock[0] = datetime(2026, 12, 28, 10, 1, 15, tzinfo=NY).astimezone(timezone.utc)
    worker.process_once()

    # 0.25% profile selects AAPL and MSFT (both >= 0.25%).
    snap_025 = repos["025"].get_snapshot()
    assert snap_025["latest_check"]["status"] == "entries_selected"
    assert snap_025["latest_check"]["strategy_version"] == "momentum-vwap-15m-v3-25bps"
    pending_025 = {row["symbol"] for row in repos["025"].pending_orders()}
    assert pending_025 == {"AAPL", "MSFT"}

    # 0.50% profile selects only AAPL (+0.60% >= 0.50%, MSFT +0.30% < 0.50%).
    snap_050 = repos["050"].get_snapshot()
    assert snap_050["latest_check"]["status"] == "entries_selected"
    assert snap_050["latest_check"]["strategy_version"] == "momentum-vwap-15m-v3-50bps"
    pending_050 = {row["symbol"] for row in repos["050"].pending_orders()}
    assert pending_050 == {"AAPL"}

    # 0.75% profile selects nothing (neither >= 0.75%).
    snap_075 = repos["075"].get_snapshot()
    assert snap_075["latest_check"]["status"] == "no_entries"
    assert snap_075["latest_check"]["strategy_version"] == "momentum-vwap-15m-v3"
    assert repos["075"].pending_orders() == []


def test_api_routes_isolate_profiles_via_query_param(tmp_path, monkeypatch):
    base = str(tmp_path / "paper_trading_v3.sqlite3")
    monkeypatch.setenv("PAPER_TRADING_DB_PATH", base)
    init_paper_trading_routes = _load_paper_routes()
    app = Flask(__name__)
    app.register_blueprint(init_paper_trading_routes())
    client = app.test_client()

    # Default returns 075 profile metadata and all 7 profiles
    res_default = client.get("/api/paper-trading").get_json()
    assert res_default["profile"]["id"] == "075"
    assert [p["id"] for p in res_default["profiles"]] == [
        "025",
        "050",
        "075",
        "vwap_pullback",
        "orb_rvol",
        "vwap_reversion",
        "defensive_rs",
    ]
    assert res_default["account"]["automation_enabled"] is True

    # Pause automation ONLY on the 025 profile
    res_toggle = client.post("/api/paper-trading/automation?profile=025", json={"enabled": False})
    assert res_toggle.status_code == 200
    assert res_toggle.get_json()["profile"]["id"] == "025"
    assert res_toggle.get_json()["account"]["automation_enabled"] is False

    # 050 and 075 remain enabled
    assert client.get("/api/paper-trading?profile=050").get_json()["account"]["automation_enabled"] is True
    assert client.get("/api/paper-trading?profile=075").get_json()["account"]["automation_enabled"] is True

    # Invalid profile returns 400
    bad = client.get("/api/paper-trading?profile=invalid")
    assert bad.status_code == 400
