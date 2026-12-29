"""Offline unit tests for dynamic Ollama model discovery, /api/models, and model routing."""

from __future__ import annotations

import importlib.util
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
import requests
from flask import Flask

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "web"))

from config import Config, derive_ollama_tags_url
from routes.api_routes import init_api_routes
from routes.stock_routes import init_stock_routes
from services.llm_service import LLMService, format_model_label


def _make_config(
    *,
    provider: str = "ollama",
    ollama_url: str = "http://localhost:11434/api/chat",
    model_map: dict[str, str] | None = None,
    tags_timeout: float = 2.5,
    llm_timeout: int = 60,
):
    return SimpleNamespace(
        LLM_PROVIDER=provider,
        OLLAMA_URL=ollama_url,
        MODEL_MAP=dict(Config.DEFAULT_MODEL_MAP if model_map is None else model_map),
        DEFAULT_MODEL_MAP=dict(Config.DEFAULT_MODEL_MAP),
        OLLAMA_TAGS_TIMEOUT=tags_timeout,
        LLM_TIMEOUT=llm_timeout,
        GEMINI_API_KEY=None,
        GEMINI_URL=Config.GEMINI_URL,
        GEMINI_TIMEOUT=Config.GEMINI_TIMEOUT,
    )


def _mock_response(payload: dict) -> MagicMock:
    resp = MagicMock()
    resp.ok = True
    resp.status_code = 200
    resp.json.return_value = payload
    resp.raise_for_status.return_value = None
    return resp


@pytest.mark.parametrize(
    ("ollama_url", "expected_tags_url"),
    [
        ("http://localhost:11434/api/chat", "http://localhost:11434/api/tags"),
        ("http://127.0.0.1:11434/api/generate", "http://127.0.0.1:11434/api/tags"),
        ("http://host:11434/ollama/api/chat", "http://host:11434/ollama/api/tags"),
        ("http://localhost:11434", "http://localhost:11434/api/tags"),
        ("http://localhost:11434/", "http://localhost:11434/api/tags"),
    ],
)
def test_derive_ollama_tags_url(ollama_url, expected_tags_url):
    assert derive_ollama_tags_url(ollama_url) == expected_tags_url


def test_discover_models_filters_embeddings_deduplicates_and_prefers_gemma3_latest(monkeypatch):
    tags_payload = {
        "models": [
            {"name": "nomic-embed-text:latest"},
            {"name": "mxbai-embed-large:latest"},
            {"name": "bge-large:latest"},
            {"name": "snowflake-arctic-embed:latest"},
            {"name": "all-minilm:l6-v2"},
            {"name": "llama3:latest"},
            {"name": "gemma3:12b"},
            {"name": "gemma3:latest"},
            {"name": "gemma3:12b"},
            {"name": "qwen3.6:latest"},
        ]
    }
    get_mock = MagicMock(return_value=_mock_response(tags_payload))
    monkeypatch.setattr("services.llm_service.requests.get", get_mock)

    svc = LLMService(_make_config())
    result = svc.discover_models()

    get_mock.assert_called_once_with("http://localhost:11434/api/tags", timeout=2.5)
    assert result["provider"] == "ollama"
    assert result["source"] == "ollama_tags"
    assert result["default_model"] == "gemma3:latest"
    assert result["models"] == [
        {"id": "llama3:latest", "label": "Llama 3"},
        {"id": "gemma3:12b", "label": "Gemma 3 (12B)"},
        {"id": "gemma3:latest", "label": "Gemma 3"},
        {"id": "qwen3.6:latest", "label": "Qwen 3.6"},
    ]
    assert svc.default_model == "gemma3:latest"


@pytest.mark.parametrize(
    ("installed_names", "expected_default"),
    [
        (["llama3:latest", "gemma3:12b", "qwen3.6:latest"], "gemma3:12b"),
        (["mistral:7b", "llama3:latest"], "mistral:7b"),
    ],
)
def test_discover_models_default_model_selection_without_gemma3_latest(
    monkeypatch, installed_names, expected_default
):
    tags_payload = {"models": [{"name": name} for name in installed_names]}
    monkeypatch.setattr(
        "services.llm_service.requests.get",
        MagicMock(return_value=_mock_response(tags_payload)),
    )

    svc = LLMService(_make_config())
    result = svc.discover_models()

    assert result["source"] == "ollama_tags"
    assert result["default_model"] == expected_default
    assert svc.default_model == expected_default


@pytest.mark.parametrize(
    "error",
    [
        requests.ConnectionError("connection refused"),
        requests.Timeout("request timed out"),
    ],
)
def test_discover_models_falls_back_on_connection_error_or_timeout(monkeypatch, error):
    monkeypatch.setattr("services.llm_service.requests.get", MagicMock(side_effect=error))

    svc = LLMService(_make_config())
    result = svc.discover_models()

    expected_tags = list(dict.fromkeys(Config.DEFAULT_MODEL_MAP.values()))
    assert result["provider"] == "ollama"
    assert result["source"] == "fallback"
    assert result["default_model"] == "gemma3:latest"
    assert result["models"] == [
        {"id": tag, "label": format_model_label(tag)} for tag in expected_tags
    ]


@pytest.mark.parametrize(
    "tags_payload",
    [
        {"models": []},
        {
            "models": [
                {"name": "nomic-embed-text:latest"},
                {"name": "mxbai-embed-large:latest"},
                {"name": "bge-large:latest"},
            ]
        },
    ],
)
def test_discover_models_falls_back_when_no_chat_models_returned(monkeypatch, tags_payload):
    monkeypatch.setattr(
        "services.llm_service.requests.get",
        MagicMock(return_value=_mock_response(tags_payload)),
    )

    svc = LLMService(_make_config())
    result = svc.discover_models()

    expected_tags = list(dict.fromkeys(Config.DEFAULT_MODEL_MAP.values()))
    assert result["provider"] == "ollama"
    assert result["source"] == "fallback"
    assert result["default_model"] == "gemma3:latest"
    assert result["models"] == [
        {"id": tag, "label": format_model_label(tag)} for tag in expected_tags
    ]


def test_discover_models_for_gemini_provider_skips_http_and_returns_gemini(monkeypatch):
    get_mock = MagicMock(side_effect=AssertionError("requests.get must not be called for Gemini"))
    monkeypatch.setattr("services.llm_service.requests.get", get_mock)

    svc = LLMService(_make_config(provider="gemini"))
    result = svc.discover_models()

    get_mock.assert_not_called()
    assert result == {
        "provider": "gemini",
        "source": "fallback",
        "default_model": "gemini",
        "models": [{"id": "gemini", "label": "Gemini"}],
    }


def test_api_models_serves_cached_startup_list_and_refreshes_on_query_param(monkeypatch):
    initial_tags = {"models": [{"name": "gemma3:12b"}, {"name": "llama3:latest"}]}
    refreshed_tags = {
        "models": [
            {"name": "gemma3:12b"},
            {"name": "llama3:latest"},
            {"name": "qwen3:32b"},
        ]
    }
    get_mock = MagicMock(
        side_effect=[_mock_response(initial_tags), _mock_response(refreshed_tags)]
    )
    monkeypatch.setattr("services.llm_service.requests.get", get_mock)

    llm_svc = LLMService(_make_config())
    llm_svc.discover_models()
    assert get_mock.call_count == 1

    app = Flask(__name__)
    app.register_blueprint(init_api_routes(MagicMock(), llm_service=llm_svc))
    client = app.test_client()

    # Repeated GET /api/models serves cached startup discovery without re-querying Ollama.
    resp1 = client.get("/api/models")
    resp2 = client.get("/api/models")
    assert resp1.status_code == 200
    assert resp2.status_code == 200
    assert get_mock.call_count == 1
    expected_cached = {
        "provider": "ollama",
        "source": "ollama_tags",
        "default_model": "gemma3:12b",
        "models": [
            {"id": "gemma3:12b", "label": "Gemma 3 (12B)"},
            {"id": "llama3:latest", "label": "Llama 3"},
        ],
    }
    assert resp1.get_json() == expected_cached
    assert resp2.get_json() == expected_cached

    # ?refresh=1 triggers a fresh Ollama /api/tags call and returns newly discovered models.
    resp3 = client.get("/api/models?refresh=1")
    assert resp3.status_code == 200
    assert get_mock.call_count == 2
    refreshed = resp3.get_json()
    assert refreshed["source"] == "ollama_tags"
    assert [m["id"] for m in refreshed["models"]] == [
        "gemma3:12b",
        "llama3:latest",
        "qwen3:32b",
    ]


def test_api_models_without_injected_llm_service_returns_fallback_json(monkeypatch):
    get_mock = MagicMock(side_effect=AssertionError("requests.get should not be called without refresh"))
    monkeypatch.setattr("services.llm_service.requests.get", get_mock)

    app = Flask(__name__)
    app.register_blueprint(init_api_routes(MagicMock()))
    client = app.test_client()

    resp = client.get("/api/models")
    assert resp.status_code == 200
    payload = resp.get_json()
    assert payload["source"] == "fallback"
    assert isinstance(payload["provider"], str) and payload["provider"]
    assert isinstance(payload["default_model"], str) and payload["default_model"]
    assert isinstance(payload["models"], list) and len(payload["models"]) >= 1
    assert all("id" in item and "label" in item for item in payload["models"])
    get_mock.assert_not_called()


def test_llm_service_resolve_model_and_call_ollama_posts_full_tag(monkeypatch):
    tags_payload = {"models": [{"name": "gemma3:12b"}, {"name": "llama3:latest"}]}
    monkeypatch.setattr(
        "services.llm_service.requests.get",
        MagicMock(return_value=_mock_response(tags_payload)),
    )

    cfg = _make_config(ollama_url="http://localhost:11434/api/chat")
    svc = LLMService(cfg)
    svc.discover_models()

    assert svc.default_model == "gemma3:12b"
    assert svc.resolve_model("gemma3:12b") == "gemma3:12b"
    assert svc.resolve_model("gemma3") == "gemma3:12b"
    assert svc.resolve_model("llama3") == "llama3:latest"
    assert svc.resolve_model("mistral:7b") == "mistral:7b"
    assert svc.resolve_model("") == svc.default_model
    assert svc.resolve_model(None) == svc.default_model

    post_resp = _mock_response({"message": {"content": "hello from gemma3:12b"}})
    post_mock = MagicMock(return_value=post_resp)
    monkeypatch.setattr("services.llm_service.requests.post", post_mock)

    reply = svc._call_ollama("hello", "gemma3:12b")
    assert reply == "hello from gemma3:12b"
    post_mock.assert_called_once()
    assert post_mock.call_args.args[0] == "http://localhost:11434/api/chat"
    assert post_mock.call_args.kwargs["json"]["model"] == "gemma3:12b"


def test_chat_route_defaults_to_llm_service_default_model_when_omitted():
    agent_service = MagicMock()
    agent_service.llm = SimpleNamespace(default_model="gemma3:12b")
    agent_service.run.return_value = {
        "reply": "NVDA summary",
        "tool_updates": [],
        "analysis_html": "",
        "last_analyzed_ticker": "NVDA",
    }

    app = Flask(__name__)
    app.secret_key = "test-secret"
    app.register_blueprint(init_stock_routes(agent_service))
    client = app.test_client()

    resp = client.post(
        "/chat",
        json={"history": [{"role": "user", "content": "Analyze NVDA"}]},
    )

    assert resp.status_code == 200
    assert resp.get_json()["reply"] == "NVDA summary"
    agent_service.run.assert_called_once()
    call_kwargs = agent_service.run.call_args.kwargs
    assert call_kwargs["user_message"] == "Analyze NVDA"
    assert call_kwargs["model_key"] == "gemma3:12b"
    assert call_kwargs["last_analyzed_ticker"] == ""


def test_frontend_model_selector_wiring_sanity():
    services_js = (ROOT / "web" / "services.js").read_text(encoding="utf-8")
    components_js = (ROOT / "web" / "js" / "components" / "chat-interface.js").read_text(encoding="utf-8")
    index_html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")

    # services.js defines fetchAvailableModels calling /api/models
    assert "async function fetchAvailableModels()" in services_js
    assert "fetch('/api/models')" in services_js

    # components.js calls loadModels() in init(), populates availableModels, and uses default_model
    init_idx = components_js.index("init()")
    init_snippet = components_js[init_idx : init_idx + 200]
    assert "this.loadModels()" in init_snippet
    assert "this.availableModels = normalized" in components_js
    assert "data.default_model" in components_js

    # index.html binds the select dynamically via availableModels with no hardcoded llama3 option
    assert '<select x-model="modelSelect" aria-label="Select model"' in index_html
    assert '<template x-for="m in availableModels" :key="m.id">' in index_html
    assert '<option value="llama3">' not in index_html


def test_config_defaults_llm_timeout_and_ollama_think(monkeypatch):
    monkeypatch.delenv("LLM_TIMEOUT", raising=False)
    monkeypatch.delenv("OLLAMA_THINK", raising=False)
    monkeypatch.setattr("dotenv.load_dotenv", lambda *args, **kwargs: False)

    spec = importlib.util.spec_from_file_location("_config_defaults_check", ROOT / "web" / "config.py")
    fresh_config_mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fresh_config_mod)

    assert fresh_config_mod.Config.LLM_TIMEOUT == 120
    assert fresh_config_mod.Config.OLLAMA_THINK is False


def test_call_ollama_streams_ndjson_with_think_false_and_closes_response(monkeypatch):
    stream_lines = [
        "",
        json.dumps({"message": {"role": "assistant", "content": "Hello "}, "done": False}),
        json.dumps({"message": {"role": "assistant", "content": "world!"}, "done": False}),
        json.dumps({"message": {"role": "assistant", "content": ""}, "done": True}),
    ]
    stream_resp = MagicMock()
    stream_resp.status_code = 200
    stream_resp.raise_for_status.return_value = None
    stream_resp.iter_lines.return_value = iter(stream_lines)

    captured = {}

    def fake_post(url, **kwargs):
        captured["url"] = url
        captured["stream"] = kwargs.get("stream")
        captured["timeout"] = kwargs.get("timeout")
        captured["json"] = dict(kwargs["json"])
        return stream_resp

    monkeypatch.setattr("services.llm_service.requests.post", fake_post)

    cfg = _make_config(ollama_url="http://localhost:11434/api/chat", llm_timeout=120)
    cfg.OLLAMA_THINK = False
    svc = LLMService(cfg)

    reply = svc._call_ollama("say hi", "gemma3:latest")

    assert reply == "Hello world!"
    assert captured["url"] == "http://localhost:11434/api/chat"
    assert captured["stream"] is True
    assert captured["timeout"] == 120
    assert captured["json"]["model"] == "gemma3:latest"
    assert captured["json"]["stream"] is True
    assert captured["json"]["think"] is False
    stream_resp.iter_lines.assert_called_once_with(decode_unicode=True)
    stream_resp.close.assert_called_once()


def test_call_ollama_retries_without_think_on_http_400(monkeypatch):
    first_resp = MagicMock()
    first_resp.status_code = 400

    second_lines = [
        json.dumps({"message": {"content": "Retry "}, "done": False}),
        json.dumps({"message": {"content": "succeeded"}, "done": True}),
    ]
    second_resp = MagicMock()
    second_resp.status_code = 200
    second_resp.raise_for_status.return_value = None
    second_resp.iter_lines.return_value = iter(second_lines)

    posted_payloads: list[dict] = []
    responses = [first_resp, second_resp]

    def fake_post(url, **kwargs):
        posted_payloads.append(dict(kwargs["json"]))
        return responses.pop(0)

    monkeypatch.setattr("services.llm_service.requests.post", fake_post)

    cfg = _make_config(ollama_url="http://localhost:11434/api/chat", llm_timeout=120)
    cfg.OLLAMA_THINK = False
    svc = LLMService(cfg)

    reply = svc._call_ollama("hello", "gemma3:latest")

    assert reply == "Retry succeeded"
    assert len(posted_payloads) == 2
    assert posted_payloads[0]["think"] is False
    assert posted_payloads[0]["stream"] is True
    assert "think" not in posted_payloads[1]
    assert posted_payloads[1]["stream"] is True
    first_resp.close.assert_called_once()
    second_resp.close.assert_called_once()


def test_call_ollama_timeout_returns_friendly_message_without_raw_internals(monkeypatch):
    monkeypatch.setattr(
        "services.llm_service.requests.post",
        MagicMock(
            side_effect=requests.ReadTimeout(
                "HTTPConnectionPool(host='localhost', port=11434): Read timed out. (read timeout=120)"
            )
        ),
    )

    cfg = _make_config(llm_timeout=120)
    cfg.OLLAMA_THINK = False
    svc = LLMService(cfg)

    reply = svc._call_ollama("analyze NVDA", "gemma4:latest")

    assert "gemma4:latest" in reply
    assert "timed out" in reply.lower()
    assert "120s" in reply
    assert "HTTPConnectionPool" not in reply


def test_frontend_autoscroll_and_components_cache_bust_wiring():
    components_js = (ROOT / "web" / "js" / "components" / "chat-interface.js").read_text(encoding="utf-8")
    index_html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")

    send_start = components_js.index("async sendMessage(")
    send_end = components_js.index("moveIndexSelection(", send_start)
    send_body = components_js[send_start:send_end]
    scroll_idx = send_body.index("this.$nextTick(() => this.scrollToBottom())")
    fetch_idx = send_body.index("await sendChatMessage(")
    assert scroll_idx < fetch_idx

    handle_start = components_js.index("handleChatResponse(data)")
    handle_end = components_js.index("stopProcessing()", handle_start)
    handle_body = components_js[handle_start:handle_end]
    conv_idx = handle_body.index("if (data.reply && !data.analysis_html)")
    assert "this.$nextTick(() => this.scrollToBottom())" in handle_body[conv_idx:]

    scroll_fn_start = components_js.index("scrollToBottom()")
    scroll_fn_end = components_js.index("formatMessage(", scroll_fn_start)
    scroll_fn_body = components_js[scroll_fn_start:scroll_fn_end]
    assert "Math.max(document.documentElement.scrollHeight, document.body.scrollHeight)" in scroll_fn_body

    assert "/static/components.js?v=17" in index_html


@pytest.mark.parametrize(
    ("tag", "details", "expected"),
    [
        ("gemma3:latest", None, "Gemma 3"),
        ("gemma3:12b", None, "Gemma 3 (12B)"),
        ("llama3:latest", None, "Llama 3"),
        ("llama3.2:3b", None, "Llama 3.2 (3B)"),
        ("qwen3.6:latest", None, "Qwen 3.6"),
        ("qwen2.5-coder:7b", None, "Qwen 2.5 Coder (7B)"),
        ("deepseek-r1:14b", None, "DeepSeek R1 (14B)"),
        ("codellama:7b-instruct", None, "Code Llama (7B)"),
        ("gpt-oss:20b", None, "GPT OSS (20B)"),
        ("mixtral:8x7b", None, "Mixtral (8x7B)"),
        ("phi4:14b", None, "Phi 4 (14B)"),
        ("library/mistral:latest", None, "Mistral"),
        ("hf.co/user/gemma3:q4_K_M", {"parameter_size": "12.2B"}, "Gemma 3 (12.2B)"),
        ("qwen3:cloud", None, "Qwen 3 (Cloud)"),
    ],
)
def test_format_model_label_produces_human_readable_names(tag, details, expected):
    assert format_model_label(tag, details) == expected


def test_discover_models_disambiguates_colliding_friendly_labels(monkeypatch):
    tags_payload = {
        "models": [
            {"name": "gemma3:12b"},
            {"name": "gemma3:12b-it-qat"},
            {"name": "gemma3:latest"},
        ]
    }
    monkeypatch.setattr(
        "services.llm_service.requests.get",
        MagicMock(return_value=_mock_response(tags_payload)),
    )

    svc = LLMService(_make_config())
    result = svc.discover_models()

    assert result["models"] == [
        {"id": "gemma3:12b", "label": "Gemma 3 (12B) [12b]"},
        {"id": "gemma3:12b-it-qat", "label": "Gemma 3 (12B) [12b-it-qat]"},
        {"id": "gemma3:latest", "label": "Gemma 3"},
    ]


def test_config_defaults_ollama_num_ctx_and_keep_alive(monkeypatch):
    monkeypatch.delenv("OLLAMA_NUM_CTX", raising=False)
    monkeypatch.delenv("OLLAMA_KEEP_ALIVE", raising=False)
    monkeypatch.setattr("dotenv.load_dotenv", lambda *args, **kwargs: False)

    spec = importlib.util.spec_from_file_location("_config_ollama_perf_check", ROOT / "web" / "config.py")
    fresh_config_mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fresh_config_mod)

    assert fresh_config_mod.Config.OLLAMA_NUM_CTX == 4096
    assert fresh_config_mod.Config.OLLAMA_KEEP_ALIVE == "5m"


def test_call_ollama_includes_num_ctx_and_keep_alive_and_preserves_on_400_retry(monkeypatch):
    first_resp = MagicMock()
    first_resp.status_code = 400

    second_lines = [
        json.dumps({"message": {"content": "OK"}, "done": True}),
    ]
    second_resp = MagicMock()
    second_resp.status_code = 200
    second_resp.raise_for_status.return_value = None
    second_resp.iter_lines.return_value = iter(second_lines)

    posted_payloads: list[dict] = []
    responses = [first_resp, second_resp]

    def fake_post(url, **kwargs):
        posted_payloads.append(json.loads(json.dumps(kwargs["json"])))
        return responses.pop(0)

    monkeypatch.setattr("services.llm_service.requests.post", fake_post)

    cfg = _make_config(ollama_url="http://localhost:11434/api/chat", llm_timeout=120)
    cfg.OLLAMA_THINK = False
    cfg.OLLAMA_NUM_CTX = 4096
    cfg.OLLAMA_KEEP_ALIVE = "5m"
    svc = LLMService(cfg)

    reply = svc._call_ollama("hello", "gemma4:latest")

    assert reply == "OK"
    assert len(posted_payloads) == 2
    assert posted_payloads[0]["think"] is False
    assert posted_payloads[0]["options"] == {"num_ctx": 4096}
    assert posted_payloads[0]["keep_alive"] == "5m"
    assert "think" not in posted_payloads[1]
    assert posted_payloads[1]["options"] == {"num_ctx": 4096}
    assert posted_payloads[1]["keep_alive"] == "5m"


def test_chat_with_tools_includes_and_omits_num_ctx_and_keep_alive(monkeypatch):
    posted_payloads: list[dict] = []

    def fake_post(url, **kwargs):
        posted_payloads.append(json.loads(json.dumps(kwargs["json"])))
        return _mock_response({"message": {"content": "done", "tool_calls": []}})

    monkeypatch.setattr("services.llm_service.requests.post", fake_post)

    cfg_default = _make_config()
    cfg_default.OLLAMA_NUM_CTX = 4096
    cfg_default.OLLAMA_KEEP_ALIVE = "5m"
    svc_default = LLMService(cfg_default)
    result = svc_default.chat_with_tools(
        messages=[{"role": "user", "content": "check AAPL"}],
        tools=[{"type": "function", "function": {"name": "resolve_ticker"}}],
        model_key="gemma4:latest",
    )
    assert result == {"content": "done", "tool_calls": []}
    assert posted_payloads[0]["options"] == {"num_ctx": 4096}
    assert posted_payloads[0]["keep_alive"] == "5m"

    cfg_disabled = _make_config()
    cfg_disabled.OLLAMA_NUM_CTX = 0
    cfg_disabled.OLLAMA_KEEP_ALIVE = ""
    svc_disabled = LLMService(cfg_disabled)
    svc_disabled.chat_with_tools(
        messages=[{"role": "user", "content": "check AAPL"}],
        tools=[],
        model_key="gemma4:latest",
    )
    assert "options" not in posted_payloads[1]
    assert "keep_alive" not in posted_payloads[1]


def test_prompt_to_ollama_messages_plain_prompt():
    from services.llm_service import _prompt_to_ollama_messages

    assert _prompt_to_ollama_messages("plain prompt") == [
        {"role": "user", "content": "plain prompt"}
    ]


def test_prompt_to_ollama_messages_standard_build_chat_prompt_drops_trailing_assistant():
    from services.agent_prompts import build_chat_prompt
    from services.llm_service import _prompt_to_ollama_messages

    prompt = build_chat_prompt("You are TickerTalk.", "Analyze NVDA", [])
    messages = _prompt_to_ollama_messages(prompt)

    assert messages == [
        {"role": "system", "content": "You are TickerTalk."},
        {"role": "user", "content": "Analyze NVDA"},
    ]


def test_prompt_to_ollama_messages_multiturn_splits_prose_and_injected_blocks():
    from services.llm_service import _prompt_to_ollama_messages

    transcript = (
        "[SYSTEM]\n"
        "You are TickerTalk.\n\n"
        "[User]\n"
        "Check PLTR\n\n"
        "[Assistant]\n"
        "Resolving ticker now.\n"
        "[Tool result for resolve_ticker]\n"
        '{"ticker": "PLTR", "company_name": "Palantir"}\n\n'
        "[Assistant]\n"
        "[TECHNICAL DATA for PLTR]\n"
        "RSI: 62.5\n\n"
        "[Assistant]"
    )
    messages = _prompt_to_ollama_messages(transcript)

    assert messages == [
        {"role": "system", "content": "You are TickerTalk."},
        {"role": "user", "content": "Check PLTR"},
        {"role": "assistant", "content": "Resolving ticker now."},
        {
            "role": "user",
            "content": '[Tool result for resolve_ticker]\n{"ticker": "PLTR", "company_name": "Palantir"}',
        },
        {"role": "user", "content": "[TECHNICAL DATA for PLTR]\nRSI: 62.5"},
    ]


def test_call_ollama_sends_structured_system_messages_for_transcript_prompt(monkeypatch):
    from services.agent_prompts import build_chat_prompt

    captured_payloads: list[dict] = []

    def fake_post(url, **kwargs):
        captured_payloads.append(json.loads(json.dumps(kwargs["json"])))
        resp = MagicMock()
        resp.status_code = 200
        resp.raise_for_status.return_value = None
        resp.iter_lines.return_value = iter(
            [json.dumps({"message": {"content": "Structured reply"}, "done": True})]
        )
        return resp

    monkeypatch.setattr("services.llm_service.requests.post", fake_post)

    cfg = _make_config()
    cfg.OLLAMA_NUM_CTX = 4096
    cfg.OLLAMA_KEEP_ALIVE = "5m"
    svc = LLMService(cfg)

    prompt = build_chat_prompt(
        "System rules here.",
        "What is the P/E?",
        [
            {"role": "user", "content": "Analyze NVDA"},
            {"role": "assistant", "content": "NVDA is rated BUY."},
        ],
    )
    reply = svc._call_ollama(prompt, "gemma4:latest")

    assert reply == "Structured reply"
    assert len(captured_payloads) == 1
    sent_messages = captured_payloads[0]["messages"]
    assert sent_messages[0] == {"role": "system", "content": "System rules here."}
    assert sent_messages[1] == {"role": "user", "content": "Analyze NVDA"}
    assert sent_messages[2] == {"role": "assistant", "content": "NVDA is rated BUY."}
    assert sent_messages[3] == {"role": "user", "content": "What is the P/E?"}


def test_format_ollama_timing_stats_formats_breakdown_and_handles_edge_cases():
    from services.llm_service import _format_ollama_timing_stats

    full = _format_ollama_timing_stats(
        {
            "load_duration": 200_000_000,
            "prompt_eval_count": 512,
            "prompt_eval_duration": 2_100_000_000,
            "eval_count": 140,
            "eval_duration": 16_100_000_000,
        }
    )
    assert full == " (load=0.2s, prompt=512t/2.1s, gen=140t/16.1s, 8.7 tok/s)"

    assert _format_ollama_timing_stats(None) == ""
    assert _format_ollama_timing_stats({}) == ""
    assert _format_ollama_timing_stats({"done": True}) == ""

    zero_eval = _format_ollama_timing_stats({"eval_count": 10, "eval_duration": 0})
    assert zero_eval == " (gen=10t/0.0s)"
    assert "tok/s" not in zero_eval


def test_call_ollama_logs_timing_breakdown_from_done_chunk(monkeypatch, capsys):
    stream_lines = [
        json.dumps({"message": {"content": "Hello"}, "done": False}),
        json.dumps(
            {
                "message": {"content": ""},
                "done": True,
                "load_duration": 200_000_000,
                "prompt_eval_count": 512,
                "prompt_eval_duration": 2_100_000_000,
                "eval_count": 140,
                "eval_duration": 16_100_000_000,
            }
        ),
    ]
    stream_resp = MagicMock()
    stream_resp.status_code = 200
    stream_resp.raise_for_status.return_value = None
    stream_resp.iter_lines.return_value = iter(stream_lines)
    monkeypatch.setattr("services.llm_service.requests.post", MagicMock(return_value=stream_resp))

    svc = LLMService(_make_config())
    reply = svc._call_ollama("hi", "gemma4:latest")

    assert reply == "Hello"
    out = capsys.readouterr().out
    assert "[Ollama] Model 'gemma4:latest' response time:" in out
    assert "(load=0.2s, prompt=512t/2.1s, gen=140t/16.1s, 8.7 tok/s)" in out


def test_call_ollama_logs_plain_response_time_when_timing_fields_missing_or_zero(monkeypatch, capsys):
    no_timing_resp = MagicMock()
    no_timing_resp.status_code = 200
    no_timing_resp.raise_for_status.return_value = None
    no_timing_resp.iter_lines.return_value = iter(
        [json.dumps({"message": {"content": "Plain"}, "done": True})]
    )
    monkeypatch.setattr("services.llm_service.requests.post", MagicMock(return_value=no_timing_resp))

    svc = LLMService(_make_config())
    assert svc._call_ollama("hi", "gemma4:latest") == "Plain"
    out_plain = capsys.readouterr().out.strip()
    assert out_plain.startswith("[Ollama] Model 'gemma4:latest' response time:")
    assert "(" not in out_plain

    zero_dur_resp = MagicMock()
    zero_dur_resp.status_code = 200
    zero_dur_resp.raise_for_status.return_value = None
    zero_dur_resp.iter_lines.return_value = iter(
        [
            json.dumps(
                {
                    "message": {"content": "ZeroDur"},
                    "done": True,
                    "eval_count": 12,
                    "eval_duration": 0,
                }
            )
        ]
    )
    monkeypatch.setattr("services.llm_service.requests.post", MagicMock(return_value=zero_dur_resp))

    assert svc._call_ollama("hi", "gemma4:latest") == "ZeroDur"
    out_zero = capsys.readouterr().out.strip()
    assert "[Ollama] Model 'gemma4:latest' response time:" in out_zero
    assert "(gen=12t/0.0s)" in out_zero
    assert "tok/s" not in out_zero
