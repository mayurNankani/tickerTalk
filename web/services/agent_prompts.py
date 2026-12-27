"""Prompt utilities for agent orchestration."""

from __future__ import annotations

import os
import re
from typing import Dict, List


_TRANSIENT_ERROR_PATTERNS = (
    re.compile(r"^i ran into an issue\.?\s*please rephrase\.?$", re.IGNORECASE),
    re.compile(r"^sorry,\s+.+\s+(?:timed out|could not process your request)", re.IGNORECASE),
    re.compile(r"^sorry,\s+something went wrong\.", re.IGNORECASE),
    re.compile(r"^processing stopped\.?$", re.IGNORECASE),
)


def is_transient_error_reply(reply: str) -> bool:
    """Return True when an assistant reply is a transient error/fallback that must not pollute history."""
    plain = re.sub(r"<[^>]+>", "", reply or "").strip()
    if not plain:
        return True
    return any(pattern.search(plain) for pattern in _TRANSIENT_ERROR_PATTERNS)


def sanitize_conversation_history(
    conversation_history: List[Dict[str, str]],
) -> List[Dict[str, str]]:
    """Drop transient error assistant turns (and their paired user turns) from prompt history."""
    cleaned: List[Dict[str, str]] = []
    for msg in conversation_history or []:
        role = (msg.get("role") or "user").lower()
        content = msg.get("content") or ""
        if role == "assistant" and is_transient_error_reply(content):
            if cleaned and (cleaned[-1].get("role") or "").lower() == "user":
                cleaned.pop()
            continue
        cleaned.append(msg)
    return cleaned


def build_tool_descriptions(tool_schemas: List[Dict]) -> str:
    lines = []
    for schema in tool_schemas:
        fn = schema["function"]
        params = fn.get("parameters", {}).get("properties", {})
        param_str = ", ".join(
            f'{name} ({meta.get("type", "any")}): {meta.get("description", "")}'
            for name, meta in params.items()
        )
        lines.append(f'- {fn["name"]}: {fn["description"]}\n  Args: {param_str}')
    return "\n".join(lines)


def load_system_prompt(tool_schemas: List[Dict]) -> str:
    """Load prompt template from file and inject tool descriptions."""
    prompt_file = os.path.join(os.path.dirname(__file__), "..", "prompts", "agent_system.txt")
    prompt_file = os.path.normpath(prompt_file)
    try:
        with open(prompt_file, "r", encoding="utf-8") as file:
            template = file.read()
    except FileNotFoundError as exc:
        raise RuntimeError(f"Agent system prompt not found at {prompt_file}") from exc

    return template.replace("{tool_descriptions}", build_tool_descriptions(tool_schemas))


def build_chat_prompt(
    system_prompt: str,
    user_message: str,
    conversation_history: List[Dict[str, str]],
    ticker_hint: str = "",
) -> str:
    """Build chat transcript prompt consumed by the LLM backend."""
    prompt_parts: List[str] = [f"[SYSTEM]\n{system_prompt}\n"]
    sanitized = sanitize_conversation_history(conversation_history)
    for msg in sanitized[-10:]:
        role = msg.get("role", "user").capitalize()
        prompt_parts.append(f"[{role}]\n{msg.get('content', '')}\n")

    user_block = f"[User]\n{user_message}\n[Assistant]"
    if ticker_hint:
        user_block = f"[User]\n{user_message}\n{ticker_hint}\n[Assistant]"

    prompt_parts.append(user_block)
    return "\n".join(prompt_parts)
