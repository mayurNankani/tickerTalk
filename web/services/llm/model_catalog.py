"""Pure model catalog, label formatting, and default selection helpers."""

from __future__ import annotations

import re
from typing import Optional

_EMBEDDING_MODEL_MARKERS = (
    "embed",
    "bge-",
    "bge:",
    "snowflake-arctic-embed",
    "all-minilm",
    "mxbai-embed",
    "nomic-embed",
    "e5-",
)

_BRAND_LABELS = {
    "gemma": "Gemma",
    "llama": "Llama",
    "codellama": "Code Llama",
    "tinyllama": "TinyLlama",
    "qwen": "Qwen",
    "deepseek": "DeepSeek",
    "mistral": "Mistral",
    "mixtral": "Mixtral",
    "phi": "Phi",
    "gpt": "GPT",
    "oss": "OSS",
    "smollm": "SmolLM",
    "command": "Command",
    "yi": "Yi",
    "olmo": "OLMo",
    "granite": "Granite",
    "llava": "LLaVA",
    "starcoder": "StarCoder",
    "nemotron": "Nemotron",
    "glm": "GLM",
    "kimi": "Kimi",
    "minimax": "MiniMax",
    "vl": "VL",
    "moe": "MoE",
}

_SIZE_PREFIX_RE = re.compile(r"^(\d+(?:\.\d+)?x)?(\d+(?:\.\d+)?[bm])(?=$|[-_])", re.IGNORECASE)
_QUANT_ONLY_RE = re.compile(r"^(?:q\d[\w.]*|fp\d+|bf\d+|f\d+|int\d+|iq\d[\w.]*)$", re.IGNORECASE)
_SHORT_VERSION_RE = re.compile(r"^[rv]\d+(?:\.\d+)?$", re.IGNORECASE)
_WORD_VERSION_RE = re.compile(r"^([a-zA-Z]+)(\d+(?:\.\d+)?)$")
_IGNORED_NAME_TOKENS = {"gguf"}


def _format_name_part(raw_name: str) -> str:
    """Turn a model repository name (e.g. 'qwen2.5-coder', 'gemma3') into a readable title."""
    base = (raw_name or "").strip().rsplit("/", 1)[-1]
    if not base:
        return ""
    tokens = [tok for tok in re.split(r"[-_]+", base) if tok]
    parts: list[str] = []
    for tok in tokens:
        low = tok.lower()
        if low in _IGNORED_NAME_TOKENS:
            continue
        if low in _BRAND_LABELS:
            parts.append(_BRAND_LABELS[low])
            continue
        if _SHORT_VERSION_RE.fullmatch(tok):
            parts.append(tok.upper())
            continue
        match = _WORD_VERSION_RE.fullmatch(tok)
        if match:
            word, version = match.group(1), match.group(2)
            word_label = _BRAND_LABELS.get(word.lower(), word.capitalize())
            parts.append(f"{word_label} {version}")
            continue
        parts.append(tok.capitalize())
    return " ".join(parts) or base


def _format_param_size(raw_size: str) -> str:
    """Format a parameter size token like '12b' or '8x7b' as '12B' or '8x7B'."""
    match = _SIZE_PREFIX_RE.match((raw_size or "").strip())
    if not match:
        return ""
    multiplier, size = match.group(1), match.group(2)
    size_upper = size.upper()
    if multiplier:
        return f"{multiplier.lower()}{size_upper}"
    return size_upper


def format_model_label(tag: str, details: Optional[dict] = None) -> str:
    """Format an Ollama model tag (e.g. 'gemma3:12b') into a user-friendly label."""
    clean = (tag or "").strip()
    if not clean:
        return ""
    repo_part, _, variant_part = clean.partition(":")
    base_label = _format_name_part(repo_part)
    variant = variant_part.strip()
    if not variant or variant.lower() == "latest":
        return base_label

    size_label = _format_param_size(variant)
    if size_label:
        return f"{base_label} ({size_label})"

    if _QUANT_ONLY_RE.fullmatch(variant):
        param_size = ""
        if isinstance(details, dict) and isinstance(details.get("parameter_size"), str):
            param_size = _format_param_size(details["parameter_size"])
        return f"{base_label} ({param_size})" if param_size else base_label

    clean_variant = " ".join(
        tok.upper() if _SHORT_VERSION_RE.fullmatch(tok) else tok.capitalize()
        for tok in re.split(r"[-_]+", variant)
        if tok and not _QUANT_ONLY_RE.fullmatch(tok)
    )
    if clean_variant:
        return f"{base_label} ({clean_variant})"
    return base_label


def _build_model_entries(
    tag_details: list[tuple[str, Optional[dict]]],
) -> list[dict[str, str]]:
    """Build {id, label} entries with friendly labels, disambiguating any label collisions."""
    entries = [
        {"id": tag, "label": format_model_label(tag, details)}
        for tag, details in tag_details
    ]
    counts: dict[str, int] = {}
    for entry in entries:
        counts[entry["label"]] = counts.get(entry["label"], 0) + 1

    for entry in entries:
        if counts[entry["label"]] > 1:
            _, _, variant = entry["id"].partition(":")
            if variant:
                entry["label"] = f"{entry['label']} [{variant}]"
    return entries


def _is_embedding_model(name: str) -> bool:
    """Return True for obvious embedding-only models that should be hidden from chat selectors."""
    lowered = (name or "").strip().lower()
    if not lowered:
        return True
    base = lowered.rsplit("/", 1)[-1]
    return any(marker in lowered or base.startswith(marker) for marker in _EMBEDDING_MODEL_MARKERS)


def _select_default_model(model_ids: list[str]) -> str:
    """Deterministically choose the default chat model id."""
    for tag in model_ids:
        if tag.lower() == "gemma3:latest":
            return tag
    for tag in model_ids:
        if tag.lower().startswith("gemma3:"):
            return tag
    return model_ids[0] if model_ids else "gemma3:latest"
