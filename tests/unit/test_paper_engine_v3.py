from __future__ import annotations

import json
import logging
import sqlite3
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo
from importlib.util import module_from_spec, spec_from_file_location
from unittest.mock import MagicMock

import pytest
from flask import Flask

from adapters.paper_trading.finnhub_feed import FinnhubTradeFeed, MinuteTradeAggregator
from adapters.paper_trading.sqlite_repository import (
    LeaseRenewalResult,
    PaperTradingRepository,
    SchemaVersionError,
)
from application.paper_trading.engine import PaperTradingEngine
from application.paper_trading.service import PaperTradingService
from application.paper_trading.worker import (
    HEARTBEAT_INTERVAL_SECONDS,
    RENEW_RETRY_ATTEMPTS,
    PaperTradingWorker,
)
from core.paper_trading.universe import SEED_UNIVERSE

NY = ZoneInfo("America/New_York")


@pytest.fixture
def simulation(tmp_path):
    clock = [datetime(2026, 12, 21, 9, 30, tzinfo=NY)]
    repo = PaperTradingRepository(str(tmp_path / "paper.sqlite3"), clock=lambda: clock[0])
    for symbol in repo.list_active_symbols():
        if symbol not in {"AAPL", "MSFT"}:
            repo.remove_symbol(symbol)
    engine = PaperTradingEngine(repo)
    engine.start()
    return repo, engine, clock


def bar(at, price):
    return {
        "timestamp": at.isoformat(),
        "open": price,
        "high": price,
        "low": price,
        "close": price,
        "volume": 100,
        "trade_value": 100 * price,
    }


def run_first_cycle(simulation, symbols=("AAPL", "MSFT")):
    repo, engine, clock = simulation
    opening = clock[0]
    for minute in range(31):
        for symbol in symbols:
            price = 100 + minute * (0.07 if symbol == "AAPL" else 0.05)
            repo.store_bar(symbol, bar(opening + timedelta(minutes=minute), price))
    clock[0] = opening.replace(hour=10, minute=1, second=8)
    assert engine.run_cycle(clock[0])
    return repo.pending_orders()


def trade(engine, clock, symbol, price):
    engine.on_trade(symbol, {"timestamp": clock[0].isoformat(), "price": price, "volume": 1})


def test_ranked_cycle_is_order_independent_and_no_lookahead(simulation):
    repo, engine, clock = simulation
    orders = run_first_cycle(simulation, ("MSFT", "AAPL"))
    assert [item["symbol"] for item in orders] == ["AAPL", "MSFT"]
    snapshot = PaperTradingService(repo).snapshot()
    assert snapshot["cycle"]["covered"] == 2
    assert snapshot["signals"][0]["symbol"] == "AAPL"
    assert snapshot["signals"][0]["label"] == "Qualifies"
    trade(engine, clock, "AAPL", 102.1)
    assert repo.load_positions() == []
    clock[0] += timedelta(seconds=1)
    trade(engine, clock, "AAPL", 102.1)
    positions = repo.load_positions()
    assert len(positions) == 1
    assert 0 < positions[0].quantity < 2
    assert positions[0].quantity != int(positions[0].quantity)


def test_fractional_stop_exit_survives_delay_and_updates_ledger(simulation):
    repo, engine, clock = simulation
    run_first_cycle(simulation)
    clock[0] += timedelta(seconds=1)
    trade(engine, clock, "AAPL", 102.1)
    position = repo.load_positions()[0]
    repo.cancel_pending_buys("Test")
    breached = clock[0].replace(minute=2, second=0)
    repo.store_bar("AAPL", bar(breached, position.stop_price * 0.98))
    clock[0] = breached + timedelta(minutes=1, seconds=8)
    engine.run_cycle(clock[0])
    assert repo.pending_orders()[0]["side"] == "SELL"
    clock[0] += timedelta(minutes=4)
    trade(engine, clock, "AAPL", position.stop_price * 0.9)
    assert repo.load_positions() == []
    snapshot = repo.get_snapshot()
    assert snapshot["account"]["cash"] < 1000
    assert snapshot["trades"][0]["side"] == "SELL"


def test_disconnect_cancels_buys_and_latches_data_loss(simulation):
    repo, engine, clock = simulation
    assert run_first_cycle(simulation)
    engine.disconnected()
    assert repo.pending_orders() == []
    assert repo.data_lost(clock[0])
    assert repo.get_snapshot()["risk_guardrails"]["entry_halted"]


def test_timer_finalizes_bars_and_drops_late_trades():
    now = [datetime(2026, 12, 21, 10, 0, 30, tzinfo=NY)]
    bars, trades = [], []
    aggregator = MinuteTradeAggregator(
        lambda symbol, value: bars.append((symbol, value)),
        lambda symbol, value: trades.append((symbol, value)),
        lambda *args: None,
        clock=lambda: now[0],
    )
    at = int(now[0].timestamp() * 1000)
    assert aggregator.push("AAPL", 100, 4, at)
    aggregator.finalize(now[0])
    assert bars == []
    now[0] = now[0].replace(minute=1, second=8)
    aggregator.finalize(now[0])
    assert bars[0][1]["close"] == 100
    assert not aggregator.push("AAPL", 101, 2, at)
    assert len(trades) == 1


def test_outcome_uses_later_bar_and_does_not_change_features(simulation):
    repo, engine, clock = simulation
    run_first_cycle(simulation)
    with repo._connect() as db:
        before = db.execute(
            "SELECT features_json FROM check_signals WHERE symbol='AAPL'"
        ).fetchone()[0]
        assert db.execute(
            "SELECT status FROM outcomes WHERE symbol='AAPL' AND horizon='15m'"
        ).fetchone()[0] == "pending"
    target = clock[0].replace(minute=15, second=0)
    repo.store_bar("AAPL", bar(target, 110))
    repo.resolve_outcomes(target, target + timedelta(minutes=1))
    with repo._connect() as db:
        outcome = db.execute(
            "SELECT * FROM outcomes WHERE symbol='AAPL' AND horizon='15m'"
        ).fetchone()
        assert outcome["status"] == "observed"
        assert outcome["net_return"] == pytest.approx(outcome["gross_return"] - .005)
        assert db.execute(
            "SELECT features_json FROM check_signals WHERE symbol='AAPL'"
        ).fetchone()[0] == before


def test_old_database_is_rejected_without_writing(tmp_path):
    path = tmp_path / "old.sqlite3"
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE old_data(value TEXT)")
        db.execute("INSERT INTO old_data VALUES ('preserve')")
    before = path.read_bytes()
    with pytest.raises(SchemaVersionError):
        PaperTradingRepository(str(path))
    assert path.read_bytes() == before


def test_missing_key_releases_worker_lease(simulation):
    repo, _, _ = simulation
    with pytest.raises(RuntimeError, match="FINNHUB_API_KEY is missing"):
        PaperTradingWorker(repo, "").run()
    assert repo.acquire_lease("other")
    assert repo.release_lease("other")


@pytest.mark.parametrize("symbol", sorted(SEED_UNIVERSE))
def test_watchlist_can_remove_and_restore_each_seed(tmp_path, symbol):
    repo = PaperTradingRepository(str(tmp_path / "paper.sqlite3"))
    repo.remove_symbol(symbol)
    assert symbol not in repo.list_active_symbols()
    repo.add_symbol(symbol)
    assert symbol in repo.list_active_symbols()


def test_early_close_and_closed_holiday_fail_closed(tmp_path):
    from core.paper_trading.calendar import session_for

    session = session_for(datetime(2026, 12, 24, 10, tzinfo=NY))
    assert session.close_at.hour == 13
    assert session.flatten_at.hour == 12 and session.flatten_at.minute == 45
    assert session_for(datetime(2026, 12, 25, 10, tzinfo=NY)) is None


def test_api_contract_and_validation(simulation):
    repo, _, _ = simulation
    path = Path(__file__).parents[2] / "web" / "routes" / "paper_trading_routes.py"
    spec = spec_from_file_location("_paper_routes_v3", path)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    app = Flask(__name__)
    app.register_blueprint(module.init_paper_trading_routes(repo))
    client = app.test_client()
    payload = client.get("/api/paper-trading").get_json()
    assert payload["account"]["starting_cash"] == 1000
    assert payload["account"]["automation_enabled"] is True
    assert payload["cycle"]["status"] == "no_check_yet"
    assert payload["market_session"]["is_trading_day"]
    assert "Not checked" in payload["not_checked"]
    assert client.post("/api/paper-trading/automation", json={"enabled": "yes"}).status_code == 400
    assert client.post("/api/paper-trading/watchlist", json={"symbol": "AAPL!", "action": "add"}).status_code == 400
    assert client.post("/api/paper-trading/watchlist", json={"symbol": "NEWCO", "action": "add"}).status_code == 400
    assert client.post("/api/paper-trading/watchlist", json={"symbol": "AAPL", "action": "remove"}).status_code == 200
    assert client.post("/api/paper-trading/watchlist", json={"symbol": "AAPL", "action": "add"}).status_code == 200
    assert client.post("/api/paper-trading/automation", json={"enabled": False}).get_json()["account"]["automation_enabled"] is False


def test_guardrail_halt_is_persistent_and_inclusive(simulation):
    repo, _, clock = simulation
    repo.update_risk_guardrails(clock[0].isoformat())
    with repo._connect() as db:
        db.execute("UPDATE account SET cash=990 WHERE id=1")
    assert repo.update_risk_guardrails(clock[0].isoformat())["daily"]["entry_halted"]
    with repo._connect() as db:
        db.execute("UPDATE account SET cash=1000 WHERE id=1")
    reopened = PaperTradingRepository(repo.db_path, clock=lambda: clock[0])
    assert reopened.risk_guardrail_status()["daily"]["entry_halted"]


def test_worker_lease_excludes_other_owner(simulation):
    repo, _, _ = simulation
    assert repo.acquire_lease("first")
    assert not repo.acquire_lease("second")
    assert not repo.release_lease("second")
    assert repo.release_lease("first")


def test_data_loss_override_persists_allows_entries_and_restores_halt(simulation):
    repo, engine, clock = simulation
    repo.mark_data_lost(clock[0])
    assert repo.data_lost(clock[0])
    repo.set_data_loss_halt(False)
    snapshot = repo.get_snapshot()
    assert snapshot["data"]["data_lost_today"]
    assert not snapshot["data"]["data_loss_halt_enabled"]
    assert not repo.data_lost(clock[0])

    orders = run_first_cycle(simulation)
    assert len(orders) == 2
    clock[0] += timedelta(seconds=1)
    trade(engine, clock, "AAPL", 102.1)
    assert [position.symbol for position in repo.load_positions()] == ["AAPL"]
    assert len(repo.pending_orders()) == 1

    reopened = PaperTradingRepository(repo.db_path, clock=lambda: clock[0])
    assert not reopened.get_snapshot()["data"]["data_loss_halt_enabled"]
    reopened.set_data_loss_halt(True)
    assert reopened.data_lost(clock[0])
    assert reopened.pending_orders() == []
    assert reopened.get_snapshot()["risk_guardrails"]["entry_halted"]


def test_data_loss_override_does_not_bypass_missing_history(simulation):
    repo, engine, clock = simulation
    repo.mark_data_lost(clock[0])
    repo.set_data_loss_halt(False)
    clock[0] = clock[0].replace(hour=10, minute=1, second=8)
    assert engine.run_cycle(clock[0])
    assert repo.pending_orders() == []
    assert repo.get_snapshot()["latest_check"]["status"] == "low_coverage"


def test_data_loss_halt_api_validates_and_persists(simulation):
    repo, _, _ = simulation
    path = Path(__file__).parents[2] / "web" / "routes" / "paper_trading_routes.py"
    spec = spec_from_file_location("_paper_routes_halt", path)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    app = Flask(__name__)
    app.register_blueprint(module.init_paper_trading_routes(repo))
    client = app.test_client()

    assert client.post("/api/paper-trading/data-loss-halt", json={"enabled": "false"}).status_code == 400
    response = client.post("/api/paper-trading/data-loss-halt", json={"enabled": False})
    assert response.status_code == 200
    assert response.get_json()["data"]["data_loss_halt_enabled"] is False
    assert client.post("/api/paper-trading/data-loss-halt", json={"enabled": True}).get_json()["data"]["data_loss_halt_enabled"] is True


def test_one_day_vwap_override_is_recorded_and_expires(simulation):
    repo, _, clock = simulation
    repo.disable_vwap_today()
    reopened = PaperTradingRepository(repo.db_path, clock=lambda: clock[0])
    assert reopened.vwap_disabled(clock[0])
    assert reopened.get_snapshot()["data"]["vwap_disabled_today"]

    orders = run_first_cycle(simulation)
    assert orders
    with repo._connect() as db:
        cycle = db.execute("SELECT strategy_version FROM cycles").fetchone()
        row = db.execute(
            "SELECT feature_schema_version, flags_json FROM check_signals WHERE symbol='AAPL'"
        ).fetchone()
    assert cycle["strategy_version"] == "momentum-only-15m-one-day-v1"
    assert row["feature_schema_version"] == "intraday-30m-no-vwap-v1"
    assert "vwap_disabled" in row["flags_json"]

    clock[0] += timedelta(days=1)
    assert not reopened.vwap_disabled(clock[0])
    assert not reopened.get_snapshot()["data"]["vwap_disabled_today"]


@pytest.mark.parametrize("renewal_error", [False, sqlite3.OperationalError("database is locked")])
def test_heartbeat_failure_stops_worker_and_marks_run_failed(simulation, monkeypatch, renewal_error):
    repo, _, _ = simulation
    worker = PaperTradingWorker(repo, "test-key")
    worker.engine = MagicMock()
    monkeypatch.setattr("application.paper_trading.worker.finnhub_feed.websocket", object())
    monkeypatch.setattr(worker, "_run_feed", lambda: None)
    if isinstance(renewal_error, Exception):
        monkeypatch.setattr(repo, "renew_lease", MagicMock(side_effect=renewal_error))
    else:
        monkeypatch.setattr(repo, "renew_lease", MagicMock(return_value=False))

    heartbeat = worker._heartbeat
    immediate_stop = MagicMock()
    immediate_stop.wait.return_value = False
    monkeypatch.setattr(worker, "_heartbeat", lambda _stop: heartbeat(immediate_stop))

    with pytest.raises(RuntimeError, match="paper-trading SQLite lease"):
        worker.run()

    with repo._connect() as db:
        run = db.execute(
            "SELECT status, error FROM worker_runs WHERE run_id=?", (worker.owner,)
        ).fetchone()
    assert run["status"] == "failed"
    assert "paper-trading SQLite lease" in run["error"]
    assert repo.acquire_lease("other")
    assert repo.release_lease("other")


def test_restart_cancels_pending_entries_without_replaying(simulation):
    repo, _, clock = simulation
    assert run_first_cycle(simulation)
    restarted = PaperTradingEngine(repo)
    restarted.start()
    assert repo.pending_orders() == []
    assert not restarted.run_cycle(clock[0])


def test_delayed_trade_does_not_fill_order(simulation):
    repo, engine, clock = simulation
    run_first_cycle(simulation)
    delayed = clock[0] + timedelta(seconds=1)
    clock[0] += timedelta(minutes=2)
    engine.on_trade("AAPL", {"timestamp": delayed.isoformat(), "price": 102, "volume": 1})
    assert repo.load_positions() == []


def test_watchlist_removal_retains_holding_and_queues_exit(simulation):
    repo, engine, clock = simulation
    run_first_cycle(simulation)
    clock[0] += timedelta(seconds=1)
    trade(engine, clock, "AAPL", 102.1)
    repo.remove_symbol("AAPL")
    assert "AAPL" in repo.list_collection_symbols()
    clock[0] += timedelta(minutes=1)
    engine.run_cycle(clock[0])
    assert any(order["symbol"] == "AAPL" and order["side"] == "SELL" for order in repo.pending_orders())
    clock[0] += timedelta(seconds=1)
    trade(engine, clock, "AAPL", 101)
    assert not repo.load_positions()


def test_open_gains_are_included_in_equity(simulation):
    repo, engine, clock = simulation
    run_first_cycle(simulation)
    clock[0] += timedelta(seconds=1)
    trade(engine, clock, "AAPL", 102.1)
    repo.store_bar("AAPL", bar(clock[0].replace(second=0) + timedelta(minutes=1), 120))
    snapshot = repo.get_snapshot()
    assert snapshot["account"]["equity"] > 1000
    assert snapshot["account"]["unrealized_pnl"] > 0


def test_bar_store_is_idempotent(simulation):
    repo, _, clock = simulation
    repo.store_bar("AAPL", bar(clock[0], 100))
    repo.store_bar("AAPL", bar(clock[0], 120))
    assert repo.get_bars("AAPL")[0]["close"] == 100


def test_live_stop_requires_a_subsequent_trade_and_ignores_pre_entry_prints(simulation):
    repo, engine, clock = simulation
    run_first_cycle(simulation)
    clock[0] += timedelta(seconds=1)
    trade(engine, clock, "AAPL", 102.1)
    position = repo.load_positions()[0]
    repo.cancel_pending_buys("Test")
    engine._reload_pending()
    before_entry = clock[0] - timedelta(seconds=0.5)
    engine.on_trade("AAPL", {
        "timestamp": before_entry.isoformat(), "price": position.stop_price * .9, "volume": 1,
    })
    assert repo.pending_orders() == []
    clock[0] += timedelta(seconds=1)
    trade(engine, clock, "AAPL", position.stop_price * .99)
    assert repo.pending_orders()[0]["side"] == "SELL"
    assert repo.load_positions()
    clock[0] += timedelta(seconds=1)
    trade(engine, clock, "AAPL", position.stop_price * .98)
    assert repo.load_positions() == []


@pytest.mark.parametrize("symbols", [("AAPL", "MSFT"), ("MSFT", "AAPL")])
def test_streamed_bars_rank_after_timer_regardless_of_arrival_order(simulation, symbols):
    repo, engine, clock = simulation
    opening = clock[0]
    for minute in range(31):
        start = opening + timedelta(minutes=minute)
        clock[0] = start + timedelta(seconds=9)
        for symbol in symbols:
            price = 100 + minute * (.07 if symbol == "AAPL" else .05)
            engine.handle_trade(symbol, price, 100, int((start + timedelta(seconds=1)).timestamp() * 1000))
        clock[0] = start + timedelta(minutes=1, seconds=8)
        engine.tick()
    assert [item["symbol"] for item in repo.pending_orders()] == ["AAPL", "MSFT"]
    assert repo.load_positions() == []


def test_early_close_queues_flatten_before_1300(simulation):
    repo, engine, clock = simulation
    run_first_cycle(simulation)
    clock[0] += timedelta(seconds=1)
    trade(engine, clock, "AAPL", 102.1)
    repo.cancel_pending_buys("Test")
    clock[0] = datetime(2026, 12, 24, 12, 45, 8, tzinfo=NY)
    engine.run_cycle(clock[0])
    assert any(order["code"] == "flatten" for order in repo.pending_orders())


def test_late_trade_halts_entries_and_preserves_finalized_bar(simulation):
    repo, engine, clock = simulation
    event_at = clock[0] + timedelta(seconds=1)
    clock[0] += timedelta(seconds=2)
    engine.handle_trade("AAPL", 100, 1, int(event_at.timestamp() * 1000))
    clock[0] = clock[0].replace(minute=31, second=8)
    engine.tick()
    engine.handle_trade("AAPL", 120, 1, int(event_at.timestamp() * 1000))
    assert repo.data_lost(clock[0])
    assert repo.get_bars("AAPL")[0]["close"] == 100


def test_sqlite_connect_uses_synchronous_normal(simulation):
    repo, _, _ = simulation
    with repo._connect() as db:
        mode = db.execute("PRAGMA synchronous").fetchone()[0]
    assert mode == 1


def test_renew_lease_renewed_and_reclaimed_after_expiry(simulation, monkeypatch):
    repo, _, _ = simulation
    wall = [1_000.0]
    monkeypatch.setattr(
        "adapters.paper_trading.sqlite_repository.time",
        SimpleNamespace(time=lambda: wall[0]),
    )
    assert repo.acquire_lease("worker-a", ttl_seconds=60)

    wall[0] = 1_020.0
    renewed = repo.renew_lease("worker-a", ttl_seconds=60)
    assert isinstance(renewed, LeaseRenewalResult)
    assert renewed.status == "renewed"
    assert renewed.ok is True
    assert bool(renewed) is True
    assert renewed.expected_owner == "worker-a"
    assert renewed.current_owner == "worker-a"
    assert renewed.previous_expires_at == pytest.approx(1_060.0)
    assert renewed.expired_by_seconds == 0.0
    with repo._connect() as db:
        row = db.execute("SELECT owner, expires_at FROM worker_lease WHERE id=1").fetchone()
    assert row["owner"] == "worker-a"
    assert row["expires_at"] == pytest.approx(1_080.0)

    wall[0] = 1_105.0
    reclaimed = repo.renew_lease("worker-a", ttl_seconds=60)
    assert reclaimed.status == "reclaimed_after_expiry"
    assert reclaimed.ok is True
    assert bool(reclaimed) is True
    assert reclaimed.expected_owner == "worker-a"
    assert reclaimed.current_owner == "worker-a"
    assert reclaimed.previous_expires_at == pytest.approx(1_080.0)
    assert reclaimed.expired_by_seconds == pytest.approx(25.0)
    with repo._connect() as db:
        row = db.execute("SELECT owner, expires_at FROM worker_lease WHERE id=1").fetchone()
    assert row["owner"] == "worker-a"
    assert row["expires_at"] == pytest.approx(1_165.0)


def test_renew_lease_stolen_and_missing_fail_closed(simulation, monkeypatch):
    repo, _, _ = simulation
    wall = [2_000.0]
    monkeypatch.setattr(
        "adapters.paper_trading.sqlite_repository.time",
        SimpleNamespace(time=lambda: wall[0]),
    )
    assert repo.acquire_lease("first", ttl_seconds=60)

    wall[0] = 2_090.0
    assert repo.acquire_lease("other", ttl_seconds=60)
    with repo._connect() as db:
        other_before = dict(
            db.execute("SELECT owner, expires_at, heartbeat_at FROM worker_lease WHERE id=1").fetchone()
        )

    wall[0] = 2_100.0
    stolen = repo.renew_lease("first", ttl_seconds=60)
    assert stolen.status == "stolen"
    assert stolen.ok is False
    assert bool(stolen) is False
    assert stolen.expected_owner == "first"
    assert stolen.current_owner == "other"
    with repo._connect() as db:
        other_after = dict(
            db.execute("SELECT owner, expires_at, heartbeat_at FROM worker_lease WHERE id=1").fetchone()
        )
    assert other_after == other_before

    assert repo.release_lease("other")
    missing = repo.renew_lease("other", ttl_seconds=60)
    assert missing.status == "missing"
    assert missing.ok is False
    assert bool(missing) is False
    assert missing.expected_owner == "other"
    assert missing.current_owner is None
    assert missing.previous_expires_at is None
    assert missing.expired_by_seconds is None
    with repo._connect() as db:
        assert db.execute("SELECT * FROM worker_lease WHERE id=1").fetchone() is None


@pytest.mark.parametrize("data_loss_halt_enabled", [True, False])
def test_worker_uncontested_reclaim_recovers_and_handles_regular_session_pause(
    simulation, monkeypatch, caplog, data_loss_halt_enabled
):
    repo, _, clock = simulation
    worker = PaperTradingWorker(repo, "test-key")
    worker.engine.start()
    orders = run_first_cycle((repo, worker.engine, clock))
    assert len(orders) == 2
    if not data_loss_halt_enabled:
        repo.set_data_loss_halt(False)

    # Same timestamp as order creation opens a partial 10:01 bar without filling pending buys.
    worker.engine.handle_trade("AAPL", 102.5, 50, int(clock[0].timestamp() * 1000))
    assert len(repo.pending_orders()) == 2

    wall = [5_000.0]
    mono = [500.0]
    monkeypatch.setattr(
        "adapters.paper_trading.sqlite_repository.time",
        SimpleNamespace(time=lambda: wall[0]),
    )
    monkeypatch.setattr(
        "application.paper_trading.worker.time",
        SimpleNamespace(time=lambda: wall[0], monotonic=lambda: mono[0]),
    )
    assert repo.acquire_lease(worker.owner, ttl_seconds=60)
    fake_feed = MagicMock()
    worker._feed = fake_feed

    class OnePauseStop:
        def __init__(self):
            self.calls = 0

        def wait(self, _timeout=None):
            self.calls += 1
            if self.calls == 1:
                wall[0] += 95.0
                mono[0] += 10.0
                return False
            return True

    with caplog.at_level(logging.WARNING, logger="paper_trading"):
        worker._heartbeat(OnePauseStop())

    assert not worker._stop.is_set()
    assert worker._lease_failure is None
    fake_feed.stop.assert_called_once()
    warnings = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert any(
        "wall_delta_s=95.00" in msg
        and "monotonic_delta_s=10.00" in msg
        and "expired_by_s=35.00" in msg
        for msg in warnings
    )
    with repo._connect() as db:
        lease_row = db.execute("SELECT owner, expires_at FROM worker_lease WHERE id=1").fetchone()
    assert lease_row["owner"] == worker.owner
    assert lease_row["expires_at"] == pytest.approx(5_095.0 + 60.0)

    # Decision thread runs handle_pause via process_once().
    worker.process_once()

    assert repo.pending_orders() == []
    with repo._connect() as db:
        gaps = [row["reason"] for row in db.execute("SELECT reason FROM gaps").fetchall()]
    assert any(
        "wall gap 95.0s" in reason
        and "expired by 35.0s" in reason
        and "Unfinished minutes were discarded." in reason
        for reason in gaps
    )
    # Advancing past 10:01+grace confirms the partial 10:01 bar was discarded, not persisted.
    clock[0] = clock[0].replace(minute=2, second=10)
    worker.engine.aggregator.finalize(clock[0])
    assert repo.get_bars("AAPL")[-1]["timestamp"] == "2026-12-21T15:00:00Z"

    snapshot = repo.get_snapshot()
    assert snapshot["data"]["data_lost_today"] is True
    assert snapshot["data"]["data_loss_halt_enabled"] is data_loss_halt_enabled
    assert repo.data_lost(clock[0]) is data_loss_halt_enabled


def test_handle_pause_outside_regular_session_discards_bars_without_data_loss(simulation):
    repo, engine, clock = simulation
    clock[0] = datetime(2026, 12, 21, 15, 59, 30, tzinfo=NY)
    engine.handle_trade("AAPL", 105.0, 25, int(clock[0].timestamp() * 1000))

    clock[0] = datetime(2026, 12, 21, 18, 30, 0, tzinfo=NY)
    engine.handle_pause(wall_delta_s=120.0, expired_by_s=60.0)
    engine.aggregator.finalize(clock[0])

    assert repo.get_bars("AAPL") == []
    assert not repo.data_lost(clock[0])
    assert not repo.get_snapshot()["data"]["data_lost_today"]
    with repo._connect() as db:
        assert db.execute("SELECT COUNT(*) FROM gaps").fetchone()[0] == 0


@pytest.mark.parametrize("failure_status", ["stolen", "missing"])
def test_worker_fails_closed_on_stolen_or_missing_lease(
    simulation, monkeypatch, caplog, failure_status
):
    repo, _, _ = simulation
    wall = [10_000.0]
    mono = [1_000.0]
    monkeypatch.setattr(
        "adapters.paper_trading.sqlite_repository.time",
        SimpleNamespace(time=lambda: wall[0]),
    )
    monkeypatch.setattr(
        "application.paper_trading.worker.time",
        SimpleNamespace(time=lambda: wall[0], monotonic=lambda: mono[0]),
    )
    worker = PaperTradingWorker(repo, "test-key")
    worker.engine = MagicMock()
    monkeypatch.setattr("application.paper_trading.worker.finnhub_feed.websocket", object())
    monkeypatch.setattr(worker, "_run_feed", lambda: None)

    ready = threading.Event()
    original_process_once = worker.process_once

    def synchronized_process_once(timeout=0.0):
        ready.set()
        original_process_once(timeout=0.01)

    monkeypatch.setattr(worker, "process_once", synchronized_process_once)

    heartbeat = worker._heartbeat

    class FailLeaseStop:
        def __init__(self):
            self.calls = 0

        def wait(self, _timeout=None):
            self.calls += 1
            if self.calls > 1:
                return True
            assert ready.wait(timeout=2.0)
            wall[0] += 90.0
            mono[0] += 10.0
            if failure_status == "stolen":
                assert repo.acquire_lease("other-owner", ttl_seconds=60)
            else:
                assert repo.release_lease(worker.owner)
            return False

    monkeypatch.setattr(worker, "_heartbeat", lambda _stop: heartbeat(FailLeaseStop()))

    with (
        caplog.at_level(logging.ERROR, logger="paper_trading"),
        pytest.raises(RuntimeError, match=f"paper-trading SQLite lease.*{failure_status}"),
    ):
        worker.run()

    assert worker._stop.is_set()
    errors = [r.getMessage() for r in caplog.records if r.levelno == logging.ERROR]
    expected_current = "other-owner" if failure_status == "stolen" else "None"
    assert any(
        f"status={failure_status}" in msg
        and f"expected_owner={worker.owner}" in msg
        and f"current_owner={expected_current}" in msg
        and "wall_delta_s=" in msg
        and "monotonic_delta_s=" in msg
        and "expired_by_s=" in msg
        for msg in errors
    )
    with repo._connect() as db:
        run = db.execute(
            "SELECT status, error FROM worker_runs WHERE run_id=?", (worker.owner,)
        ).fetchone()
        lease_row = db.execute("SELECT owner FROM worker_lease WHERE id=1").fetchone()
        collector_row = db.execute(
            "SELECT collector_running FROM collector_status WHERE id=1"
        ).fetchone()
    assert run["status"] == "failed"
    assert "paper-trading SQLite lease" in run["error"]
    assert failure_status in run["error"]
    if failure_status == "stolen":
        assert lease_row is not None and lease_row["owner"] == "other-owner"
        assert collector_row["collector_running"] == 1
    else:
        assert lease_row is None


def test_worker_retries_transient_sqlite_operational_error_and_stays_alive(
    simulation, monkeypatch, caplog
):
    repo, _, _ = simulation
    worker = PaperTradingWorker(repo, "test-key")
    assert repo.acquire_lease(worker.owner, ttl_seconds=60)

    real_renew = repo.renew_lease
    attempts = {"count": 0}

    def flaky_renew(owner, ttl_seconds=60):
        attempts["count"] += 1
        if attempts["count"] <= 2:
            raise sqlite3.OperationalError("database is locked")
        return real_renew(owner, ttl_seconds=ttl_seconds)

    monkeypatch.setattr(repo, "renew_lease", flaky_renew)
    monkeypatch.setattr("application.paper_trading.worker.RENEW_RETRY_DELAY_SECONDS", 0.01)

    class OneHeartbeatStop:
        def __init__(self):
            self.heartbeats = 0
            self.retry_waits = 0

        def wait(self, timeout=None):
            if timeout == HEARTBEAT_INTERVAL_SECONDS:
                self.heartbeats += 1
                return self.heartbeats > 1
            self.retry_waits += 1
            return False

    fake_stop = OneHeartbeatStop()
    with caplog.at_level(logging.WARNING, logger="paper_trading"):
        worker._heartbeat(fake_stop)

    assert attempts["count"] == 3
    assert fake_stop.retry_waits == 2
    assert not worker._stop.is_set()
    assert worker._lease_failure is None
    warnings = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 2
    assert all("Transient SQLite error renewing paper-trading lease" in msg for msg in warnings)
    assert not [r for r in caplog.records if r.levelno >= logging.ERROR]


def test_worker_stops_after_persistent_sqlite_operational_error_exhausts_retries(
    simulation, monkeypatch, caplog
):
    repo, _, _ = simulation
    worker = PaperTradingWorker(repo, "test-key")
    worker.engine = MagicMock()
    monkeypatch.setattr("application.paper_trading.worker.finnhub_feed.websocket", object())
    monkeypatch.setattr(worker, "_run_feed", lambda: None)
    monkeypatch.setattr("application.paper_trading.worker.RENEW_RETRY_DELAY_SECONDS", 0.01)
    renew_mock = MagicMock(side_effect=sqlite3.OperationalError("database is locked"))
    monkeypatch.setattr(repo, "renew_lease", renew_mock)

    heartbeat = worker._heartbeat
    immediate_stop = MagicMock()
    immediate_stop.wait.return_value = False
    monkeypatch.setattr(worker, "_heartbeat", lambda _stop: heartbeat(immediate_stop))

    with (
        caplog.at_level(logging.WARNING, logger="paper_trading"),
        pytest.raises(RuntimeError, match="Could not renew paper-trading SQLite lease"),
    ):
        worker.run()

    assert renew_mock.call_count == RENEW_RETRY_ATTEMPTS
    assert worker._stop.is_set()
    warnings = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    errors = [r.getMessage() for r in caplog.records if r.levelno == logging.ERROR]
    assert len(warnings) == RENEW_RETRY_ATTEMPTS - 1
    assert any("Could not renew paper-trading SQLite lease" in msg for msg in errors)
    with repo._connect() as db:
        run = db.execute(
            "SELECT status, error FROM worker_runs WHERE run_id=?", (worker.owner,)
        ).fetchone()
    assert run["status"] == "failed"
    assert "Could not renew paper-trading SQLite lease" in run["error"]
    assert repo.acquire_lease("other")
    assert repo.release_lease("other")


@pytest.mark.parametrize(
    ("payload", "expected_detail"),
    [
        (
            {"type": "error", "msg": "Subscribing to too many symbols"},
            "Subscribing to too many symbols",
        ),
        (
            {"type": "error", "message": "Invalid token secret-key-123"},
            "Invalid token [redacted]",
        ),
        (
            {"type": "error"},
            "Unknown Finnhub WebSocket error",
        ),
    ],
)
def test_finnhub_feed_surfaces_error_frames_and_ignores_ping(caplog, payload, expected_detail):
    trades = []
    statuses = []
    feed = FinnhubTradeFeed(
        api_key="secret-key-123",
        symbols=lambda: ["AAPL"],
        on_trade=lambda *args: trades.append(args),
        status=lambda **kwargs: statuses.append(kwargs),
    )

    with caplog.at_level(logging.ERROR, logger="paper_trading"):
        feed._on_message(None, json.dumps({"type": "ping"}))
        assert statuses == []
        assert trades == []
        assert caplog.records == []

        feed._on_message(None, json.dumps(payload))

    assert trades == []
    assert len(statuses) == 1
    status_update = statuses[0]
    assert "connected" not in status_update
    assert status_update["error"] == f"Finnhub WebSocket error: {expected_detail}"
    assert "secret-key-123" not in status_update["error"]
    errors = [r.getMessage() for r in caplog.records if r.levelno == logging.ERROR]
    assert errors == [f"Finnhub WebSocket error: {expected_detail}"]


def test_finnhub_feed_serializes_concurrent_open_and_sync_and_cleans_up_on_close():
    symbols = ["AAPL", "MSFT", "NVDA", "TSLA"]
    statuses = []
    feed = FinnhubTradeFeed(
        api_key="test-key",
        symbols=lambda: list(symbols),
        on_trade=lambda *args: None,
        status=lambda **kwargs: statuses.append(kwargs),
    )

    class StubWebSocket:
        def __init__(self):
            self.sock = SimpleNamespace(connected=True)
            self.sent: list[dict] = []
            self._guard = threading.Lock()
            self._in_flight = 0
            self.max_in_flight = 0

        def send(self, raw: str) -> None:
            with self._guard:
                self._in_flight += 1
                self.max_in_flight = max(self.max_in_flight, self._in_flight)
            try:
                time.sleep(0.005)
                frame = json.loads(raw)
                with self._guard:
                    self.sent.append(frame)
            finally:
                with self._guard:
                    self._in_flight -= 1

    ws = StubWebSocket()
    feed._ws = ws
    barrier = threading.Barrier(2)
    errors: list[BaseException] = []

    def run_open():
        try:
            barrier.wait(timeout=2.0)
            feed._on_open(ws)
        except BaseException as exc:
            errors.append(exc)

    def run_sync():
        try:
            barrier.wait(timeout=2.0)
            feed._sync()
        except BaseException as exc:
            errors.append(exc)

    t_open = threading.Thread(target=run_open)
    t_sync = threading.Thread(target=run_sync)
    t_open.start()
    t_sync.start()
    t_open.join(timeout=5.0)
    t_sync.join(timeout=5.0)

    assert not t_open.is_alive()
    assert not t_sync.is_alive()
    assert errors == []
    assert ws.max_in_flight == 1
    assert len(ws.sent) == len(symbols)
    assert all(frame["type"] == "subscribe" for frame in ws.sent)
    assert [frame["symbol"] for frame in ws.sent] == sorted(symbols)

    feed._on_close(ws, 1000, "closed")
    assert feed._subscribed == set()
    assert statuses[-1] == {"connected": False}

    ws.sent.clear()
    feed._on_open(ws)
    assert statuses[-1] == {"connected": True, "error": None}
    assert all(frame["type"] == "subscribe" for frame in ws.sent)
    assert [frame["symbol"] for frame in ws.sent] == sorted(symbols)
