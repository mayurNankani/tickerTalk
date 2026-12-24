import os
import sys
from unittest.mock import MagicMock

import requests
from flask import Flask

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "web")))


def test_logo_without_provider_image_returns_no_content(monkeypatch):
    from routes.api_routes import init_api_routes

    profile_response = MagicMock(status_code=200)
    profile_response.json.return_value = {}
    monkeypatch.setattr(requests, "get", lambda *args, **kwargs: profile_response)

    app = Flask(__name__)
    app.register_blueprint(init_api_routes(MagicMock()))

    response = app.test_client().get("/api/logo/NOLOGO")

    assert response.status_code == 204
    assert response.data == b""
