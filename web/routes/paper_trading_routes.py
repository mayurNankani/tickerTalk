"""Paper-trading API blueprint; app-factory registration belongs to the orchestrator."""

import logging
import sqlite3

from flask import Blueprint, jsonify, request

from adapters.paper_trading.sqlite_repository import PaperTradingError, PaperTradingRepository
from application.paper_trading.service import PaperTradingService

logger = logging.getLogger("paper_trading")


def init_paper_trading_routes(
    repository: PaperTradingRepository | None = None,
) -> Blueprint:
    """Create API routes without launching or owning the collector worker.

    If the database cannot be opened, the rest of the web app still starts and these
    routes answer 503 with the reason.
    """
    blueprint = Blueprint("paper_trading_api", __name__)
    try:
        service = PaperTradingService(repository or PaperTradingRepository())
    except (PaperTradingError, OSError, sqlite3.Error) as exc:
        logger.error("Paper trading is unavailable: %s", exc)
        _register_unavailable(blueprint, f"Paper trading is unavailable. {exc}")
        return blueprint

    @blueprint.get("/api/paper-trading")
    def get_paper_trading():
        return jsonify(service.snapshot())

    @blueprint.get("/api/paper-trading/status")
    def get_paper_trading_status():
        snapshot = service.snapshot()
        return jsonify({"data": snapshot["data"], "evaluation": snapshot["evaluation"]})

    @blueprint.post("/api/paper-trading/automation")
    def set_paper_trading_automation():
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict) or "enabled" not in payload:
            return _error("'enabled' boolean is required.", 400)
        try:
            snapshot = service.toggle_automation(payload["enabled"])
        except PaperTradingError as exc:
            return _error(str(exc), 400)
        return jsonify(snapshot)

    @blueprint.post("/api/paper-trading/watchlist")
    def update_paper_trading_watchlist():
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict) or not {"symbol", "action"} <= payload.keys():
            return _error("'symbol' and 'action' are required.", 400)
        try:
            snapshot = service.update_watchlist(payload["symbol"], payload["action"])
        except PaperTradingError as exc:
            return _error(str(exc), 400)
        return jsonify(snapshot)

    @blueprint.post("/api/paper-trading/data-loss-halt")
    def set_data_loss_halt():
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict) or "enabled" not in payload:
            return _error("'enabled' boolean is required.", 400)
        try:
            snapshot = service.toggle_data_loss_halt(payload["enabled"])
        except PaperTradingError as exc:
            return _error(str(exc), 400)
        return jsonify(snapshot)

    return blueprint


def _register_unavailable(blueprint: Blueprint, message: str) -> None:
    def unavailable():
        return _error(message, 503)

    for path, method in (
        ("/api/paper-trading", "GET"),
        ("/api/paper-trading/status", "GET"),
        ("/api/paper-trading/automation", "POST"),
        ("/api/paper-trading/data-loss-halt", "POST"),
        ("/api/paper-trading/watchlist", "POST"),
    ):
        blueprint.add_url_rule(
            path, f"unavailable:{path}".replace(".", "_"), unavailable, methods=[method]
        )


def _error(message: str, status: int):
    return jsonify({"error": message}), status
