"""Paper-trading API blueprint; app-factory registration belongs to the orchestrator."""

import logging
import sqlite3

from flask import Blueprint, jsonify, request

from adapters.paper_trading.sqlite_repository import PaperTradingError, PaperTradingRepository
from application.paper_trading.service import PaperTradingService
from core.paper_trading.paths import resolve_profile_db_path
from core.paper_trading.profiles import DEFAULT_PROFILE_ID, PROFILES, TradingProfile, get_profile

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
        if repository is not None:
            single_service = PaperTradingService(repository)
            services: dict[str, PaperTradingService] = {
                profile.profile_id: single_service for profile in PROFILES
            }
        else:
            services = {
                profile.profile_id: PaperTradingService(
                    PaperTradingRepository(resolve_profile_db_path(profile.profile_id))
                )
                for profile in PROFILES
            }
    except (PaperTradingError, OSError, sqlite3.Error) as exc:
        logger.error("Paper trading is unavailable: %s", exc)
        _register_unavailable(blueprint, f"Paper trading is unavailable. {exc}")
        return blueprint

    def _resolve_profile_service() -> tuple[TradingProfile | None, PaperTradingService | None, tuple | None]:
        raw_profile = request.args.get("profile")
        try:
            profile = get_profile(raw_profile)
        except ValueError as exc:
            return None, None, _error(str(exc), 400)
        return profile, services[profile.profile_id], None

    def _with_profile(payload: dict, profile: TradingProfile) -> dict:
        if (
            repository is None
            and profile.profile_id != DEFAULT_PROFILE_ID
            and isinstance(payload.get("data"), dict)
            and not payload["data"].get("collector_running")
        ):
            primary_data = services[DEFAULT_PROFILE_ID].snapshot().get("data", {})
            if primary_data.get("collector_running"):
                payload["data"]["collector_running"] = True
                payload["data"]["connected"] = bool(primary_data.get("connected"))
        payload["profile"] = profile.to_dict()
        payload["profiles"] = [item.to_dict() for item in PROFILES]
        return payload

    @blueprint.get("/api/paper-trading")
    def get_paper_trading():
        profile, service, err = _resolve_profile_service()
        if err:
            return err
        return jsonify(_with_profile(service.snapshot(), profile))

    @blueprint.get("/api/paper-trading/status")
    def get_paper_trading_status():
        profile, service, err = _resolve_profile_service()
        if err:
            return err
        snapshot = service.snapshot()
        return jsonify(
            _with_profile({"data": snapshot["data"], "evaluation": snapshot["evaluation"]}, profile)
        )

    @blueprint.post("/api/paper-trading/automation")
    def set_paper_trading_automation():
        profile, service, err = _resolve_profile_service()
        if err:
            return err
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict) or "enabled" not in payload:
            return _error("'enabled' boolean is required.", 400)
        try:
            snapshot = service.toggle_automation(payload["enabled"])
        except PaperTradingError as exc:
            return _error(str(exc), 400)
        return jsonify(_with_profile(snapshot, profile))

    @blueprint.post("/api/paper-trading/watchlist")
    def update_paper_trading_watchlist():
        profile, service, err = _resolve_profile_service()
        if err:
            return err
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict) or not {"symbol", "action"} <= payload.keys():
            return _error("'symbol' and 'action' are required.", 400)
        try:
            snapshot = service.update_watchlist(payload["symbol"], payload["action"])
        except PaperTradingError as exc:
            return _error(str(exc), 400)
        return jsonify(_with_profile(snapshot, profile))

    @blueprint.post("/api/paper-trading/data-loss-halt")
    def set_data_loss_halt():
        profile, service, err = _resolve_profile_service()
        if err:
            return err
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict) or "enabled" not in payload:
            return _error("'enabled' boolean is required.", 400)
        try:
            snapshot = service.toggle_data_loss_halt(payload["enabled"])
        except PaperTradingError as exc:
            return _error(str(exc), 400)
        return jsonify(_with_profile(snapshot, profile))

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
