"""Tool-call and JSON-reply parsing helpers for AgentService."""
from __future__ import annotations

import ast
import json
import re
from typing import Any, Dict

from .patterns import (
    _JSON_STRING_OR_TRAILING_COMMA_RE,
    _JSON_STRING_OR_UNQUOTED_KEY_RE,
    _THOUGHT_BLOCK_PATTERNS,
)


def _strip_thought_blocks(text: str) -> str:
    """Remove model reasoning/thought tags so they never leak or break tool parsing."""
    cleaned = text or ""
    for pattern in _THOUGHT_BLOCK_PATTERNS:
        cleaned = pattern.sub("", cleaned)
    return cleaned.strip()


def _strip_trailing_commas(text: str) -> str:
    """Remove trailing commas before } or ] without altering double-quoted string contents."""
    return _JSON_STRING_OR_TRAILING_COMMA_RE.sub(
        lambda m: m.group(1) if m.group(1) is not None else m.group(2),
        text,
    )


def _quote_unquoted_keys(text: str) -> str:
    """Quote unquoted object keys without altering double-quoted string contents."""
    return _JSON_STRING_OR_UNQUOTED_KEY_RE.sub(
        lambda m: m.group(1) if m.group(1) is not None else f'"{m.group(2)}":',
        text,
    )


def _normalize_tool_call_dict(data: Any) -> Dict[str, Any] | None:
    """Validate and normalize a parsed tool-call mapping (supporting 'arguments' alias)."""
    if not isinstance(data, dict):
        return None
    name = data.get("name")
    if not isinstance(name, str) or not name.strip():
        return None
    if "args" in data:
        raw_args = data.get("args")
    elif "arguments" in data:
        raw_args = data.get("arguments")
    else:
        raw_args = {}
    if raw_args is None:
        args: Any = {}
    elif isinstance(raw_args, str):
        try:
            args = json.loads(raw_args)
        except Exception:
            return None
    else:
        args = raw_args
    if not isinstance(args, dict):
        return None
    return {"name": name.strip(), "args": args}


class AgentToolParserMixin:
    """Mixin providing LLM tool-call and JSON-analysis payload parsing."""

    def _parse_gemma_call_args(self, args_blob: str) -> Dict[str, Any] | None:
        """Parse Gemma 4 native call arguments like {company_name:<|\"|>NVDA<|\"|>, limit:5}."""
        if not args_blob:
            return None
        normalized = re.sub(
            r'<\|"\|>(.*?)<\|"\|>',
            lambda m: json.dumps(m.group(1)),
            args_blob,
            flags=re.DOTALL,
        )
        normalized = _quote_unquoted_keys(normalized)
        normalized = _strip_trailing_commas(normalized)
        for parser in (json.loads, ast.literal_eval):
            try:
                parsed = parser(normalized)
                if isinstance(parsed, dict):
                    return parsed
            except Exception:
                continue
        return None

    def _parse_tool_call_payload(self, raw_inner: str) -> Dict[str, Any] | None:
        """Tolerantly parse a tool-call payload from JSON, relaxed JSON, Python dict, or Gemma 4 syntax."""
        text = _strip_thought_blocks(raw_inner or "").strip()
        if not text:
            return None

        # 1. Strip surrounding markdown code fences.
        text = re.sub(r"^```(?:json|tool_call)?\s*", "", text, flags=re.IGNORECASE)
        text = re.sub(r"\s*```$", "", text).strip()
        if not text:
            return None

        # 2. Standard strict JSON.
        try:
            parsed = _normalize_tool_call_dict(json.loads(text))
            if parsed is not None:
                return parsed
        except Exception:
            pass

        # 3. Strip trailing commas before } or ] and retry JSON.
        cleaned_commas = _strip_trailing_commas(text)
        if cleaned_commas != text:
            try:
                parsed = _normalize_tool_call_dict(json.loads(cleaned_commas))
                if parsed is not None:
                    return parsed
            except Exception:
                pass

        # 4. Extract first balanced JSON object via JSONDecoder().raw_decode.
        decoder = json.JSONDecoder()
        for candidate_text in (text, cleaned_commas):
            idx = candidate_text.find("{")
            while idx != -1:
                try:
                    obj, _ = decoder.raw_decode(candidate_text[idx:])
                    parsed = _normalize_tool_call_dict(obj)
                    if parsed is not None:
                        return parsed
                except Exception:
                    pass
                idx = candidate_text.find("{", idx + 1)

        # 5. Safe ast.literal_eval fallback for single-quoted Python dicts.
        for candidate_text in (text, cleaned_commas):
            slice_candidates = [candidate_text]
            first_brace = candidate_text.find("{")
            last_brace = candidate_text.rfind("}")
            if first_brace != -1 and last_brace != -1 and first_brace < last_brace:
                sliced = candidate_text[first_brace : last_brace + 1]
                if sliced != candidate_text:
                    slice_candidates.append(sliced)
            for cand in slice_candidates:
                if not (cand.startswith("{") and cand.endswith("}")):
                    continue
                try:
                    obj = ast.literal_eval(cand)
                    parsed = _normalize_tool_call_dict(obj)
                    if parsed is not None:
                        return parsed
                except Exception:
                    continue

        # 6. Gemma 4 native call syntax: call:tool_name{key:"val"} or call:default_api:tool_name{...}
        gemma_match = re.fullmatch(
            r"call\s*:\s*(?:[A-Za-z_][A-Za-z0-9_]*[:.])?([A-Za-z_][A-Za-z0-9_]*)\s*(\{.*\})",
            text,
            flags=re.DOTALL,
        )
        if gemma_match:
            tool_name = gemma_match.group(1).strip()
            args_dict = self._parse_gemma_call_args(gemma_match.group(2).strip())
            if args_dict is not None:
                return {"name": tool_name, "args": args_dict}

        # 7. XML-like tool tags emitted by Gemma 4 (e.g.
        #    <validator_call name="resolve_ticker" args={"company_name": "MAAS"}</validator_call>
        #    or <call name="resolve_ticker" arguments='{"company_name": "MAAS"}' />).
        xml_name_match = re.search(
            r'<[A-Za-z_][\w:-]*\b[^>]*\bname\s*=\s*["\']([^"\']+)["\']',
            text,
        )
        if xml_name_match:
            tool_name = xml_name_match.group(1).strip()
            args_dict: Dict[str, Any] | None = None
            args_attr = re.search(r'\b(?:args|arguments)\s*=\s*', text)
            if args_attr:
                tail = text[args_attr.end():].lstrip()
                if tail[:1] in {'"', "'"}:
                    quote = tail[0]
                    end_q = tail.find(quote, 1)
                    if end_q != -1:
                        args_dict = self._parse_gemma_call_args(tail[1:end_q].strip())
                elif tail.startswith("{"):
                    try:
                        obj, _ = decoder.raw_decode(tail)
                        if isinstance(obj, dict):
                            args_dict = obj
                    except Exception:
                        pass
                    if args_dict is None:
                        depth = 0
                        in_str: str | None = None
                        escaped = False
                        end_brace = -1
                        for idx, ch in enumerate(tail):
                            if in_str:
                                if escaped:
                                    escaped = False
                                elif ch == "\\":
                                    escaped = True
                                elif ch == in_str:
                                    in_str = None
                            else:
                                if ch in {'"', "'"}:
                                    in_str = ch
                                elif ch == "{":
                                    depth += 1
                                elif ch == "}":
                                    depth -= 1
                                    if depth == 0:
                                        end_brace = idx
                                        break
                        if end_brace != -1:
                            args_dict = self._parse_gemma_call_args(tail[: end_brace + 1])
            if args_dict is None:
                first_brace = text.find("{")
                last_brace = text.rfind("}")
                if first_brace != -1 and last_brace > first_brace:
                    args_dict = self._parse_gemma_call_args(text[first_brace : last_brace + 1])
                elif not args_attr:
                    args_dict = {}
            if tool_name and args_dict is not None:
                return {"name": tool_name, "args": args_dict}

        # 8. Salvage corrupted outer delimiter (e.g. Gemma 4 emitting '<"name": ...}}'
        #    instead of '{"name": ...}}', or omitting the opening '{').
        repaired_candidates: list[str] = []
        if re.match(r'^<\s*["\']name["\']\s*:', text):
            repaired_candidates.append("{" + text[1:])
        elif re.match(r'^["\']name["\']\s*:', text):
            repaired_candidates.append("{" + text)
        for cand in repaired_candidates:
            cand_clean = _strip_trailing_commas(cand)
            if not cand_clean.endswith("}"):
                cand_clean = cand_clean + "}"
            for parser in (json.loads, ast.literal_eval):
                try:
                    parsed = _normalize_tool_call_dict(parser(cand_clean))
                    if parsed is not None:
                        return parsed
                except Exception:
                    continue

        name_kv = re.search(r'["\']name["\']\s*:\s*["\']([A-Za-z_][A-Za-z0-9_]*)["\']', text)
        if name_kv:
            tool_name = name_kv.group(1).strip()
            args_kv = re.search(r'["\'](?:args|arguments)["\']\s*:\s*', text)
            args_dict_salvaged: Dict[str, Any] | None = None
            if args_kv:
                tail = text[args_kv.end():].lstrip()
                if tail.startswith("{"):
                    try:
                        obj, _ = decoder.raw_decode(tail)
                        if isinstance(obj, dict):
                            args_dict_salvaged = obj
                    except Exception:
                        pass
                    if args_dict_salvaged is None:
                        first_b = tail.find("{")
                        last_b = tail.rfind("}")
                        if first_b != -1 and last_b > first_b:
                            args_dict_salvaged = self._parse_gemma_call_args(tail[first_b : last_b + 1])
            elif "{" not in text:
                args_dict_salvaged = {}
            if tool_name and args_dict_salvaged is not None:
                return {"name": tool_name, "args": args_dict_salvaged}

        return None

    def _parse_plain_tool_call(self, raw: str) -> Dict[str, Any] | None:
        """Parse unwrapped JSON, code-fenced JSON, or bare Gemma 4 call: tool calls."""
        return self._parse_tool_call_payload(raw)

    def _parse_json_analysis_reply(self, reply: str) -> Dict[str, Any] | None:
        """Parse a model reply that is actually the tool JSON payload."""
        text = (reply or "").strip()
        if not text:
            return None

        text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
        text = re.sub(r"\s*```$", "", text)

        if not (text.startswith("{") and text.endswith("}")):
            return None

        try:
            data = json.loads(text)
        except Exception:
            return None

        if not isinstance(data, dict):
            return None

        if not data.get("ticker") or not data.get("recommendations"):
            return None

        return data
