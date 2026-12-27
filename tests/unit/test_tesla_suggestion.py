import json
import os
import sys
from unittest.mock import MagicMock, call

import pytest
from flask import Flask

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "web")))

from routes.stock_routes import init_stock_routes
from services.agent_service import AgentService
from services.agent_tools import ToolExecutor
from services.formatting_service import FormattingService


def _service(responses, card="<div class='analysis-block' data-ticker='TSLA'>card</div>"):
    executor = MagicMock()
    executor.execute.side_effect = responses
    formatter = MagicMock()
    formatter.ensure_analysis_markup.return_value = card
    formatter.append_citations_html.side_effect = lambda reply, citations: reply
    llm = MagicMock()
    return AgentService(llm, executor, formatter), executor, llm


def test_tesla_suggestion_returns_card_and_replaces_previous_ticker():
    service, executor, llm = _service([
        (json.dumps({"ticker": "TSLA"}), "Resolved Tesla"),
        (json.dumps({"ticker": "TSLA", "company_name": "Tesla", "recommendations": {}}), "Analyzed TSLA"),
    ])
    service.formatter = FormattingService()
    app = Flask(__name__)
    app.secret_key = "test"
    app.register_blueprint(init_stock_routes(service))
    client = app.test_client()
    with client.session_transaction() as session:
        session["last_analyzed_ticker"] = "NFLX"

    response = client.post("/chat", json={"history": [{"role": "user", "content": "How is Tesla doing?"}]})
    assert response.status_code == 200
    data = response.get_json()
    assert "data-ticker='TSLA'" in data["analysis_html"]
    assert executor.execute.call_args_list == [
        call("resolve_ticker", {"company_name": "Tesla"}),
        call("run_full_analysis", {"ticker": "TSLA"}),
    ]
    llm.generate_raw.assert_not_called()
    with client.session_transaction() as session:
        assert session["last_analyzed_ticker"] == "TSLA"


@pytest.mark.parametrize(
    "responses,card,expected",
    [
        ([(json.dumps({"error": "not found"}), "resolve")], "card", "couldn't resolve"),
        ([("not json", "resolve")], "card", "couldn't resolve"),
        ([(json.dumps({"ticker": "TSLA"}), "resolve"), (json.dumps({"error": "unavailable"}), "analyze")], "card", "couldn't complete"),
        ([(json.dumps({"ticker": "TSLA"}), "resolve"), (json.dumps({"ticker": "NFLX"}), "analyze")], "card", "couldn't complete"),
        ([(json.dumps({"ticker": "TSLA"}), "resolve"), (json.dumps({"ticker": "TSLA"}), "analyze")], "", "couldn't be displayed"),
    ],
)
def test_named_analysis_failure_never_promises_a_card(responses, card, expected):
    service, _, _ = _service(responses, card)
    result = service.run("How is Tesla doing?", [], last_analyzed_ticker="NFLX")
    assert expected in result["reply"]
    assert not result["analysis_html"]
    assert result["last_analyzed_ticker"] == "NFLX"


def test_generic_reply_cannot_promise_a_missing_card():
    service, _, llm = _service([])
    llm.generate_raw.return_value = "Tesla is an automaker. See the full card below."
    result = service.run("Tell me about Tesla", [])
    assert "card is not available" in result["reply"]
    assert "card below" not in result["reply"]


def test_company_name_with_invalid_direct_quote_falls_back_to_search():
    repository = MagicMock()
    repository.get_quote.return_value = {"status": "ok", "data": {"price": None}}
    repository.search_company.return_value = {"symbol": "TSLA", "long_name": "Tesla"}
    executor = ToolExecutor(repository, MagicMock())

    result, _ = executor.execute("resolve_ticker", {"company_name": "Tesla"})

    assert json.loads(result)["ticker"] == "TSLA"
    repository.search_company.assert_called_once_with("Tesla")
