"""Prompt message conversion, Ollama timing stats, and markdown-to-HTML response cleanup."""

from __future__ import annotations

import re
from typing import Optional

_OLLAMA_SECTION_RE = re.compile(r"(?m)^\[(SYSTEM|User|Assistant)\]\s*$")
_INJECTED_CONTEXT_PREFIXES = (
    "[Tool result for ",
    "[FOLLOW-UP CONTEXT",
    "[TECHNICAL DATA",
)
_INJECTED_CONTEXT_SPLIT_RE = re.compile(
    r"\n(?=\[(?:Tool result for |FOLLOW-UP CONTEXT|TECHNICAL DATA))"
)


def _prompt_to_ollama_messages(prompt: str) -> list[dict[str, str]]:
    """Parse [SYSTEM]/[User]/[Assistant] transcript prompts into structured Ollama messages."""
    if not isinstance(prompt, str) or not re.match(r"^\s*\[SYSTEM\]\s*(?:\n|$)", prompt):
        return [{"role": "user", "content": prompt}]

    matches = list(_OLLAMA_SECTION_RE.finditer(prompt))
    if not matches:
        return [{"role": "user", "content": prompt}]

    role_map = {
        "SYSTEM": "system",
        "User": "user",
        "Assistant": "assistant",
    }
    messages: list[dict[str, str]] = []
    for idx, match in enumerate(matches):
        role = role_map[match.group(1)]
        start = match.end()
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(prompt)
        content = prompt[start:end].strip()
        if not content:
            continue

        if role == "assistant":
            if content.startswith(_INJECTED_CONTEXT_PREFIXES):
                messages.append({"role": "user", "content": content})
                continue
            split_match = _INJECTED_CONTEXT_SPLIT_RE.search(content)
            if split_match:
                prose = content[: split_match.start()].strip()
                injected = content[split_match.start() + 1 :].strip()
                if prose:
                    messages.append({"role": "assistant", "content": prose})
                if injected:
                    messages.append({"role": "user", "content": injected})
                continue

        messages.append({"role": role, "content": content})

    if not messages:
        return [{"role": "user", "content": prompt}]
    return messages


def _format_ollama_timing_stats(stats: Optional[dict]) -> str:
    """Format optional Ollama /api/chat timing fields (durations in ns) for concise logs."""
    if not isinstance(stats, dict):
        return ""

    def _ns_to_sec(val: object) -> Optional[float]:
        if isinstance(val, bool) or not isinstance(val, (int, float)):
            return None
        if val < 0:
            return None
        return float(val) / 1e9

    def _int_count(val: object) -> Optional[int]:
        if isinstance(val, bool) or not isinstance(val, (int, float)):
            return None
        if val < 0:
            return None
        return int(val)

    parts: list[str] = []

    load_s = _ns_to_sec(stats.get("load_duration"))
    if load_s is not None:
        parts.append(f"load={load_s:.1f}s")

    prompt_tokens = _int_count(stats.get("prompt_eval_count"))
    prompt_s = _ns_to_sec(stats.get("prompt_eval_duration"))
    if prompt_tokens is not None and prompt_s is not None:
        parts.append(f"prompt={prompt_tokens}t/{prompt_s:.1f}s")
    elif prompt_tokens is not None:
        parts.append(f"prompt={prompt_tokens}t")
    elif prompt_s is not None:
        parts.append(f"prompt={prompt_s:.1f}s")

    eval_tokens = _int_count(stats.get("eval_count"))
    eval_s = _ns_to_sec(stats.get("eval_duration"))
    if eval_tokens is not None and eval_s is not None:
        parts.append(f"gen={eval_tokens}t/{eval_s:.1f}s")
        if eval_s > 0:
            parts.append(f"{eval_tokens / eval_s:.1f} tok/s")
    elif eval_tokens is not None:
        parts.append(f"gen={eval_tokens}t")
    elif eval_s is not None:
        parts.append(f"gen={eval_s:.1f}s")

    if not parts:
        return ""
    return f" ({', '.join(parts)})"


def clean_llm_response(response: str) -> str:
    """Remove markdown code blocks and convert markdown to HTML for direct rendering."""
    cleaned = re.sub(r"```(?:html)?\s*\n?(.*?)\n?```", r"\1", response, flags=re.DOTALL)
    cleaned = cleaned.strip("`").strip()

    cleaned = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", cleaned)
    cleaned = re.sub(r"__(.+?)__", r"<b>\1</b>", cleaned)
    cleaned = re.sub(r"(?<!\*)\*(?!\*)(.+?)(?<!\*)\*(?!\*)", r"<i>\1</i>", cleaned)
    cleaned = re.sub(r"(?<!_)_(?!_)(.+?)(?<!_)_(?!_)", r"<i>\1</i>", cleaned)

    def convert_unordered_list(text: str) -> str:
        lines = text.split("\n")
        in_list = False
        result: list[str] = []

        for line in lines:
            stripped = line.lstrip()
            if re.match(r"^[\*\-]\s+", stripped):
                if not in_list:
                    result.append("<ul>")
                    in_list = True
                item_text = re.sub(r"^[\*\-]\s+", "", stripped)
                result.append(f"<li>{item_text}</li>")
            else:
                if in_list:
                    result.append("</ul>")
                    in_list = False
                result.append(line)

        if in_list:
            result.append("</ul>")

        return "\n".join(result)

    cleaned = convert_unordered_list(cleaned)
    cleaned = re.sub(r"\n\n+", "\n", cleaned)
    cleaned = re.sub(r"(?<!</li>)(?<!</ul>)(?<!</ol>)\n(?!<ul>)(?!<ol>)(?!<li>)", " ", cleaned)
    cleaned = re.sub(r"(</ul>|</ol>)\s*(?=\w)", r"\1<br>", cleaned)
    cleaned = re.sub(r"\s*(</?(?:ul|ol|li|br)[^>]*>)\s*", r"\1", cleaned)
    return cleaned.strip()
