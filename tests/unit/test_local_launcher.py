from __future__ import annotations

import importlib.util
import os
import signal
import subprocess
import sys
import threading
import time
from io import BytesIO
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import MagicMock
from urllib.error import HTTPError

import pytest
from flask import Blueprint

from scripts import run_local, run_paper_trader


def test_collector_failure_stops_web_process(monkeypatch, capsys):
    real_popen = subprocess.Popen
    children = []

    def start_stub(_command):
        code = "import time; time.sleep(60)" if not children else "raise SystemExit(3)"
        process = real_popen([sys.executable, "-c", code])
        children.append(process)
        return process

    monkeypatch.setattr(run_local, "_check_port", lambda: None)
    monkeypatch.setattr(run_local, "_wait_for_web", lambda *_: None)
    monkeypatch.setattr(run_local.subprocess, "Popen", start_stub)
    monkeypatch.setattr(run_local, "POLL_INTERVAL", 0.01)

    assert run_local.main() == 1
    assert len(children) == 2
    assert all(process.poll() is not None for process in children)
    assert "Collector exited unexpectedly" in capsys.readouterr().err


def test_web_startup_error_does_not_start_collector(monkeypatch, capsys):
    real_popen = subprocess.Popen
    children = []

    def start_stub(_command):
        process = real_popen([sys.executable, "-c", "import time; time.sleep(60)"])
        children.append(process)
        return process

    def fail(_web, _stop):
        raise RuntimeError("paper API not ready")

    monkeypatch.setattr(run_local, "_check_port", lambda: None)
    monkeypatch.setattr(run_local, "_wait_for_web", fail)
    monkeypatch.setattr(run_local.subprocess, "Popen", start_stub)

    assert run_local.main() == 1
    assert len(children) == 1
    assert children[0].poll() is not None
    assert "paper API not ready" in capsys.readouterr().err


def test_stop_during_startup_does_not_launch_collector(monkeypatch):
    real_popen = subprocess.Popen
    children = []

    def start_stub(_command):
        process = real_popen([sys.executable, "-c", "import time; time.sleep(60)"])
        children.append(process)
        return process

    monkeypatch.setattr(run_local, "_check_port", lambda: None)
    monkeypatch.setattr(run_local, "_wait_for_web", lambda _web, stop: stop.set())
    monkeypatch.setattr(run_local.subprocess, "Popen", start_stub)

    assert run_local.main() == 0
    assert len(children) == 1
    assert children[0].poll() is not None


def test_interrupt_stops_both_children(monkeypatch):
    real_popen = subprocess.Popen
    children = []

    def start_stub(_command):
        if not children:
            code = "import time; time.sleep(60)"
        else:
            code = "import os, signal, time; time.sleep(.1); os.kill(os.getppid(), signal.SIGINT); time.sleep(60)"
        process = real_popen([sys.executable, "-c", code])
        children.append(process)
        return process

    monkeypatch.setattr(run_local, "_check_port", lambda: None)
    monkeypatch.setattr(run_local, "_wait_for_web", lambda *_: None)
    monkeypatch.setattr(run_local.subprocess, "Popen", start_stub)
    monkeypatch.setattr(run_local, "POLL_INTERVAL", 0.01)

    assert run_local.main() == 0
    assert len(children) == 2
    assert all(process.poll() is not None for process in children)


@pytest.mark.skipif(not hasattr(signal, "SIGHUP"), reason="SIGHUP is not available on this platform")
def test_sighup_stops_both_children(monkeypatch):
    real_popen = subprocess.Popen
    children = []
    previous_handler = signal.getsignal(signal.SIGHUP)

    def start_stub(_command):
        if not children:
            code = "import time; time.sleep(60)"
        else:
            code = "import os, signal, time; time.sleep(.1); os.kill(os.getppid(), signal.SIGHUP); time.sleep(60)"
        process = real_popen([sys.executable, "-c", code])
        children.append(process)
        return process

    monkeypatch.setattr(run_local, "_check_port", lambda: None)
    monkeypatch.setattr(run_local, "_wait_for_web", lambda *_: None)
    monkeypatch.setattr(run_local.subprocess, "Popen", start_stub)
    monkeypatch.setattr(run_local, "POLL_INTERVAL", 0.01)

    assert run_local.main() == 0
    assert len(children) == 2
    assert all(process.poll() is not None for process in children)
    assert signal.getsignal(signal.SIGHUP) == previous_handler


def test_readiness_rejects_unavailable_paper_api(monkeypatch):
    def fail(*_args, **_kwargs):
        raise HTTPError("http://localhost", 503, "unavailable", {}, None)

    monkeypatch.setattr(run_local, "urlopen", fail)
    web = type("Web", (), {"poll": lambda self: None})()
    with pytest.raises(RuntimeError, match="HTTP 503"):
        run_local._wait_for_web(web, threading.Event())


def test_readiness_requires_paper_account_response(monkeypatch):
    monkeypatch.setattr(run_local, "urlopen", lambda *_args, **_kwargs: BytesIO(b"{}"))
    web = type("Web", (), {"poll": lambda self: None})()
    with pytest.raises(RuntimeError, match="unexpected"):
        run_local._wait_for_web(web, threading.Event())


def test_readiness_accepts_paper_account_response(monkeypatch):
    monkeypatch.setattr(
        run_local, "urlopen", lambda *_args, **_kwargs: BytesIO(b'{"account": {}, "data": {}}')
    )
    web = type("Web", (), {"poll": lambda self: None})()
    run_local._wait_for_web(web, threading.Event())


def test_run_local_reload_flags_and_env_override(monkeypatch):
    def run_and_capture(argv=None):
        popen_calls = []
        fake_process = MagicMock()
        fake_process.poll.return_value = 0

        def fake_popen(command, **kwargs):
            popen_calls.append((command, kwargs))
            return fake_process

        monkeypatch.setattr(run_local, "_check_port", lambda: None)
        monkeypatch.setattr(run_local, "_wait_for_web", lambda _web, stop: stop.set())
        monkeypatch.setattr(run_local.subprocess, "Popen", fake_popen)

        rc = run_local.main() if argv is None else run_local.main(argv)
        assert rc == 0
        assert len(popen_calls) == 1
        return popen_calls[0]

    # Default (unset env, no CLI flags): --no-reload and no start_new_session
    monkeypatch.delenv("TICKERTALK_WEB_RELOAD", raising=False)
    cmd, kwargs = run_and_capture()
    assert "--no-reload" in cmd
    assert "--reload" not in cmd
    assert "start_new_session" not in kwargs

    # Explicit --reload CLI flag
    cmd, kwargs = run_and_capture(["--reload"])
    assert "--reload" in cmd
    assert "--no-reload" not in cmd
    if os.name == "posix":
        assert kwargs.get("start_new_session") is True

    # TICKERTALK_WEB_RELOAD=1 enables reload by default
    monkeypatch.setenv("TICKERTALK_WEB_RELOAD", "1")
    cmd, kwargs = run_and_capture()
    assert "--reload" in cmd
    assert "--no-reload" not in cmd
    if os.name == "posix":
        assert kwargs.get("start_new_session") is True

    # Explicit --no-reload overrides TICKERTALK_WEB_RELOAD=1
    cmd, kwargs = run_and_capture(["--no-reload"])
    assert "--no-reload" in cmd
    assert "--reload" not in cmd
    assert "start_new_session" not in kwargs


@pytest.mark.skipif(os.name != "posix", reason="POSIX process groups are required")
def test_stop_process_group_terminates_parent_and_child(tmp_path):
    child_pid_file = tmp_path / "child.pid"
    parent_code = (
        "import pathlib, subprocess, sys, time; "
        "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']); "
        "pathlib.Path(sys.argv[1]).write_text(str(child.pid)); "
        "time.sleep(60)"
    )
    parent = subprocess.Popen(
        [sys.executable, "-c", parent_code, str(child_pid_file)],
        start_new_session=True,
    )
    child_pid: int | None = None
    try:
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            if child_pid_file.exists():
                text = child_pid_file.read_text().strip()
                if text.isdigit():
                    child_pid = int(text)
                    break
            time.sleep(0.02)
        assert child_pid is not None, "child process did not write its PID in time"
        assert parent.poll() is None
        os.kill(child_pid, 0)

        run_local._stop_process(parent, "web app", process_group=True)
        assert parent.poll() is not None

        gone = False
        reap_deadline = time.monotonic() + 2.0
        while time.monotonic() < reap_deadline:
            try:
                os.kill(child_pid, 0)
            except ProcessLookupError:
                gone = True
                break
            time.sleep(0.02)
        assert gone, f"child process {child_pid} survived process-group shutdown"
    finally:
        if parent.poll() is None:
            try:
                os.killpg(parent.pid, signal.SIGKILL)
            except OSError:
                parent.kill()
            parent.wait(timeout=2)
        if child_pid is not None:
            try:
                os.kill(child_pid, signal.SIGKILL)
            except ProcessLookupError:
                pass


def test_run_paper_trader_registers_sigint_sigterm_and_sighup(monkeypatch):
    worker_mock = MagicMock()
    registered: dict[int, object] = {}

    monkeypatch.setattr(
        run_paper_trader.PaperTradingConfig,
        "from_env",
        classmethod(
            lambda cls: SimpleNamespace(
                db_path=":memory:",
                starting_cash=1000.0,
                finnhub_api_key="test-key",
            )
        ),
    )
    monkeypatch.setattr(run_paper_trader, "PaperTradingRepository", MagicMock())
    monkeypatch.setattr(run_paper_trader, "PaperTradingWorker", MagicMock(return_value=worker_mock))
    monkeypatch.setattr(
        run_paper_trader.signal,
        "signal",
        lambda sig, handler: registered.__setitem__(sig, handler),
    )

    assert run_paper_trader.main() == 0
    worker_mock.run.assert_called_once()

    expected_signals = [signal.SIGINT, signal.SIGTERM]
    if hasattr(signal, "SIGHUP"):
        expected_signals.append(signal.SIGHUP)

    for sig in expected_signals:
        assert sig in registered
        worker_mock.stop.reset_mock()
        registered[sig](sig, None)
        worker_mock.stop.assert_called_once()


@pytest.mark.parametrize("script_name", ["run-collector.sh", "run-web.sh", "run-local.sh"])
def test_shell_scripts_exist_are_executable_and_pass_syntax_check(script_name):
    script_path = Path(__file__).resolve().parents[2] / "scripts" / script_name
    assert script_path.is_file()
    assert os.access(script_path, os.X_OK)
    result = subprocess.run(["sh", "-n", str(script_path)], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def _load_isolated_web_app(monkeypatch):
    """Load web/app.py with stubbed dependencies so no live services or threads start."""

    class StubConfig:
        SECRET_KEY = "test-secret"
        DEBUG = False
        LLM_PROVIDER = "ollama"
        OLLAMA_URL = "http://localhost:11434"
        MODEL_MAP = {}
        MARKET_OVERVIEW_PRELOAD = False
        MARKET_OVERVIEW_CACHE_SECONDS = 300
        MARKET_OVERVIEW_REFRESH_SECONDS = 120

        def validate(self):
            return True

    stock_service_instance = MagicMock(name="stock_service_instance")
    start_worker_mock = MagicMock(return_value=True)
    warm_cache_mock = MagicMock(
        side_effect=AssertionError("warm_market_overview_cache must not be called synchronously")
    )

    config_mod = ModuleType("config")
    config_mod.Config = StubConfig

    repositories_mod = ModuleType("repositories")
    repositories_mod.StockRepository = MagicMock()

    services_mod = ModuleType("services")
    services_mod.LLMService = MagicMock()
    services_mod.StockAnalysisService = MagicMock(return_value=stock_service_instance)
    services_mod.FormattingService = MagicMock()

    agent_tools_mod = ModuleType("services.agent_tools")
    agent_tools_mod.ToolExecutor = MagicMock()

    agent_service_mod = ModuleType("services.agent_service")
    agent_service_mod.AgentService = MagicMock()

    routes_pkg = ModuleType("routes")
    stock_routes_mod = ModuleType("routes.stock_routes")
    stock_routes_mod.init_stock_routes = MagicMock(
        side_effect=lambda *_a, **_kw: Blueprint("stock_stub", __name__)
    )
    api_routes_mod = ModuleType("routes.api_routes")
    api_routes_mod.init_api_routes = MagicMock(
        side_effect=lambda *_a, **_kw: Blueprint("api_stub", __name__)
    )
    api_routes_mod.start_market_overview_refresh_worker = start_worker_mock
    api_routes_mod.warm_market_overview_cache = warm_cache_mock

    paper_routes_mod = ModuleType("routes.paper_trading_routes")
    paper_routes_mod.init_paper_trading_routes = MagicMock(
        side_effect=lambda *_a, **_kw: Blueprint("paper_stub", __name__)
    )

    for name, module in {
        "config": config_mod,
        "repositories": repositories_mod,
        "services": services_mod,
        "services.agent_tools": agent_tools_mod,
        "services.agent_service": agent_service_mod,
        "routes": routes_pkg,
        "routes.stock_routes": stock_routes_mod,
        "routes.api_routes": api_routes_mod,
        "routes.paper_trading_routes": paper_routes_mod,
    }.items():
        monkeypatch.setitem(sys.modules, name, module)

    app_path = Path(__file__).resolve().parents[2] / "web" / "app.py"
    spec = importlib.util.spec_from_file_location("_web_app_isolated", app_path)
    web_app_mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(web_app_mod)
    return web_app_mod, StubConfig, stock_service_instance, start_worker_mock, warm_cache_mock


@pytest.mark.parametrize(
    ("argv", "werkzeug_run_main", "debug", "expected"),
    [
        (["flask", "run", "--reload"], None, False, True),
        (["flask", "run", "--reload"], "true", True, False),
        (["flask", "run", "--no-reload"], None, False, False),
        (["gunicorn", "wsgi:app"], None, False, False),
        (["flask", "run"], None, True, True),
    ],
)
def test_web_app_is_reloader_parent_detection(
    monkeypatch, argv, werkzeug_run_main, debug, expected
):
    web_app_mod, StubConfig, _, _, _ = _load_isolated_web_app(monkeypatch)
    monkeypatch.setattr(sys, "argv", argv)
    if werkzeug_run_main is None:
        monkeypatch.delenv("WERKZEUG_RUN_MAIN", raising=False)
    else:
        monkeypatch.setenv("WERKZEUG_RUN_MAIN", werkzeug_run_main)

    cfg = StubConfig()
    cfg.DEBUG = debug
    assert web_app_mod._is_reloader_parent(cfg) is expected


def test_web_app_create_app_starts_background_refresh_without_sync_warm(monkeypatch):
    web_app_mod, StubConfig, stock_service_instance, start_worker_mock, warm_cache_mock = (
        _load_isolated_web_app(monkeypatch)
    )
    assert not hasattr(web_app_mod, "warm_market_overview_cache")

    cfg = StubConfig()
    cfg.MARKET_OVERVIEW_PRELOAD = True

    # 1) --no-reload / Gunicorn: starts background worker without synchronous warming
    monkeypatch.setattr(sys, "argv", ["flask", "run", "--no-reload"])
    monkeypatch.delenv("WERKZEUG_RUN_MAIN", raising=False)
    cfg.DEBUG = False
    web_app_mod.create_app(cfg)
    start_worker_mock.assert_called_once_with(
        stock_service_instance,
        cache_seconds=cfg.MARKET_OVERVIEW_CACHE_SECONDS,
        refresh_interval_seconds=cfg.MARKET_OVERVIEW_REFRESH_SECONDS,
    )
    warm_cache_mock.assert_not_called()

    # 2) Reloader parent (--reload without WERKZEUG_RUN_MAIN): skips background worker
    start_worker_mock.reset_mock()
    monkeypatch.setattr(sys, "argv", ["flask", "run", "--reload"])
    monkeypatch.delenv("WERKZEUG_RUN_MAIN", raising=False)
    cfg.DEBUG = False
    web_app_mod.create_app(cfg)
    start_worker_mock.assert_not_called()
    warm_cache_mock.assert_not_called()

    # 3) Reloader child (WERKZEUG_RUN_MAIN=true): starts background worker
    start_worker_mock.reset_mock()
    monkeypatch.setattr(sys, "argv", ["flask", "run", "--reload"])
    monkeypatch.setenv("WERKZEUG_RUN_MAIN", "true")
    cfg.DEBUG = True
    web_app_mod.create_app(cfg)
    start_worker_mock.assert_called_once_with(
        stock_service_instance,
        cache_seconds=cfg.MARKET_OVERVIEW_CACHE_SECONDS,
        refresh_interval_seconds=cfg.MARKET_OVERVIEW_REFRESH_SECONDS,
    )
    warm_cache_mock.assert_not_called()
