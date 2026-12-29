"""News article matching and context ticker extraction helpers."""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from src.tools.article_scraper import fetch_article_text


def summarize_news_article(llm: Any, article: Dict[str, Any], model_key: str) -> str:
    """Fetch article text and summarize it via the configured LLM."""
    article_url = article.get('url', '')
    article_content = fetch_article_text(article_url) if article_url else ''

    article_text = (
        f"Headline: {article.get('headline', '')}\n"
        f"URL: {article_url}\n"
        f"Summary: {article.get('summary', '')}\n"
        f"Content: {article_content}"
    )

    prompt = (
        f"Here is a news article about a stock. Please summarize it in 2-3 sentences "
        f"for a general audience.\n{article_text}\n\n"
        f"IMPORTANT: Format your response using HTML:\n"
        f"- Use <b>text</b> for important terms\n"
        f"- Use <br> for line breaks\n"
        f"- Do NOT use markdown or plain text formatting\n"
        f"If you don't have enough information, say so."
    )

    return llm.generate(prompt, model_key)


def extract_ticker_from_context(context: str, history: List) -> Optional[str]:
    """Extract ticker symbol from analysis context or history."""
    # Try to extract from data-ticker attribute in HTML
    match = re.search(r'data-ticker="([^"]+)"', context)
    if match:
        return match.group(1)

    # Try to find ticker pattern in history
    for msg in reversed(history):
        content = msg.get("content", "")
        ticker_match = re.search(r"\b([A-Z]{1,5})\b", content)
        if ticker_match:
            return ticker_match.group(1)

    return None


def find_matching_article(user_message: str, news_articles: List[Dict]) -> Optional[Dict]:
    """Find a matching news article for user's query.

    Matching strategy:
    1. Index-based ("first article", "2nd news", etc.)
    2. Direct keyword overlap between query tokens and (headline+summary)
       if the user references news/article/headline or includes deal/merger
    3. Require minimum overlap to avoid false positives on generic questions.
    """
    if not news_articles:
        return None

    msg_lower = user_message.lower()

    # Exclude broad business model questions
    business_question_patterns = [
        r'\bwhat (does|do|is)\b.*\b(company|business|they|it)\b.*\bdo\b',
        r'\b(describe|explain|tell me about)\b.*\b(business|company|products|services)\b',
        r'\bwhat (are|is) (their|its)\b.*\b(product|service|business)\b',
        r'\bhow (does|do)\b.*\b(make money|earn|revenue|operate)\b',
    ]
    if any(re.search(p, msg_lower) for p in business_question_patterns):
        return None

    # Index-based matching
    idx_match = re.search(r'(first|second|third|fourth|fifth|[0-9]+)[^\w]*(news|article|headline|story)', msg_lower)
    if idx_match:
        idx_map = {'first': 0, 'second': 1, 'third': 2, 'fourth': 3, 'fifth': 4}
        raw = idx_match.group(1).lower()
        idx = idx_map.get(raw)
        if idx is None:
            try:
                idx = int(raw) - 1
            except ValueError:
                idx = None
        if idx is not None and 0 <= idx < len(news_articles):
            return news_articles[idx]

    # Determine if user is referencing news generally
    news_intent_terms = {'news', 'article', 'headline', 'story', 'press', 'report', 'deal', 'acquisition', 'merger', 'agreement'}
    has_news_intent = any(t in msg_lower for t in news_intent_terms)
    if not has_news_intent:
        return None

    # Tokenize user query (simple split, remove stopwords)
    stopwords = {
        'the','a','an','and','or','of','in','on','for','with','about','is','to','this','that','what','does','do','tell','me','show','latest','recent','deal','headline','news','article','story'
    }
    query_tokens = [t for t in re.findall(r'[a-z0-9]+', msg_lower) if t not in stopwords]
    if not query_tokens:
        return None

    best_article = None
    best_overlap = 0.0

    for art in news_articles:
        text = ' '.join([
            (art.get('headline') or '').lower(),
            (art.get('summary') or '').lower()
        ])
        article_tokens = set(re.findall(r'[a-z0-9]+', text))
        overlap = len([t for t in query_tokens if t in article_tokens])
        if overlap == 0:
            continue
        overlap_ratio = overlap / max(len(query_tokens), 1)
        # Require at least 2 tokens or >=30% of query tokens
        if overlap >= 2 or overlap_ratio >= 0.3:
            if overlap_ratio > best_overlap:
                best_overlap = overlap_ratio
                best_article = art

    return best_article
