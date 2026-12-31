"""
Stock Routes Blueprint
Main page and chat endpoints — agentic architecture
"""

import os
from flask import Blueprint, request, jsonify, session, Response
from typing import Any
from services.agent_prompts import is_transient_error_reply
from services.agent_service import AgentService


def init_stock_routes(agent_service: AgentService, **_kwargs):
    """
    Initialize stock routes.

    Args:
        agent_service: AgentService instance that owns the full agentic loop.
        **_kwargs: Ignored — kept for backwards-compat with app.py call site.
    """
    stock_bp = Blueprint('stock', __name__)

    def render_page(page: str):
        try:
            routes_dir = os.path.dirname(os.path.abspath(__file__))
            web_dir = os.path.dirname(routes_dir)
            html_path = os.path.join(web_dir, 'index.html')
            with open(html_path, 'r', encoding='utf-8') as f:
                content = f.read()
            is_paper_page = page == 'paper'
            content = content.replace(
                '<body>',
                f'<body class="{"paper-page" if is_paper_page else "chat-page"}">',
                1,
            )
            content = content.replace(
                '<title>TickerTalk</title>',
                f'<title>TickerTalk{" · Paper Trading" if is_paper_page else ""}</title>',
                1,
            )
            content = content.replace(
                'data-current-chat',
                'aria-current="page"' if not is_paper_page else '',
                1,
            )
            content = content.replace(
                'data-current-paper',
                'aria-current="page"' if is_paper_page else '',
                1,
            )
            response = Response(content, mimetype='text/html')
            response.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate'
            response.headers['Pragma'] = 'no-cache'
            return response
        except Exception as e:
            return f"Error loading page: {e}", 500

    @stock_bp.route('/')
    def index():
        """Serve the stock-analysis chat page."""
        return render_page('chat')

    @stock_bp.route('/paper-trading')
    def paper_trading():
        """Serve the paper-trading dashboard page."""
        return render_page('paper')

    @stock_bp.route('/chat', methods=['POST'])
    def chat():
        """Single unified chat handler — agent decides what to do."""
        data = request.get_json() or {}
        # history from client: [{role, content}, ...] — plain text only, no HTML blobs
        client_history: list = data.get('history', [])
        raw_default = getattr(getattr(agent_service, 'llm', None), 'default_model', None)
        default_model = (
            raw_default.strip()
            if isinstance(raw_default, str) and raw_default.strip()
            else 'gemma3'
        )
        raw_model = data.get('model')
        model_key: str = (
            raw_model.strip()
            if isinstance(raw_model, str) and raw_model.strip()
            else default_model
        )

        if not client_history:
            return jsonify({'reply': 'Please ask about a stock or company.'})

        user_message: str = client_history[-1].get('content', '')

        # Conversation history stored in session (plain text, small)
        # We use the session copy as source of truth, not the client copy,
        # to avoid injecting large HTML blobs back from the browser.
        conv_history: list = session.get('conversation_history', [])
        last_analyzed_ticker: str = session.get('last_analyzed_ticker', '')
        active_scope: str = session.get('active_scope', '')

        result = agent_service.run(
            user_message=user_message,
            conversation_history=conv_history,
            model_key=model_key,
            last_analyzed_ticker=last_analyzed_ticker,
            active_scope=active_scope,
        )

        reply: str = result.get('reply', '')
        tool_updates: list = result.get('tool_updates', [])
        analysis_html: str = result.get('analysis_html', '')
        market_pulse_html: str = result.get('market_pulse_html', '')

        # Persist conversation in session (plain text only — never store HTML cards),
        # skipping transient error/fallback turns so models never mimic past errors.
        if analysis_html or market_pulse_html or not is_transient_error_reply(reply):
            conv_history.append({'role': 'user', 'content': user_message})
            conv_history.append({'role': 'assistant', 'content': reply})
            # Keep last 20 turns to avoid session growth
            session['conversation_history'] = conv_history[-20:]

        returned_scope = (result.get('active_scope') or '').strip().lower()
        if returned_scope in ('market', 'stock'):
            session['active_scope'] = returned_scope

        # Preserve last_analyzed_ticker unchanged during market-level turns.
        resolved_ticker = (result.get('last_analyzed_ticker') or '').upper().strip()
        if resolved_ticker and returned_scope != 'market':
            session['last_analyzed_ticker'] = resolved_ticker

        session.modified = True

        response_payload: dict[str, Any] = {
            'reply': reply,
            'tool_updates': tool_updates,
        }
        if analysis_html:
            response_payload['analysis_html'] = analysis_html
        if market_pulse_html:
            response_payload['market_pulse_html'] = market_pulse_html

        analyze_ticker = (result.get('analyze_ticker') or '').upper().strip()
        if (
            analyze_ticker
            and not analysis_html
            and not market_pulse_html
            and returned_scope != 'market'
            and not analyze_ticker.startswith('^')
        ):
            response_payload['analyze_ticker'] = analyze_ticker

        return jsonify(response_payload)

    @stock_bp.route('/chat/reset', methods=['POST'])
    def reset_chat():
        """Clear server-side conversation history, active ticker, and scope context."""
        session.pop('conversation_history', None)
        session.pop('last_analyzed_ticker', None)
        session.pop('active_scope', None)
        session.modified = True
        return jsonify({'status': 'ok'})

    return stock_bp
