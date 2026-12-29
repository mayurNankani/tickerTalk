"""
LLM Service
Business logic for Language Model interactions
"""

import json
import logging
import time
import requests
from typing import Optional
from config import Config, derive_ollama_tags_url

from .llm.formatting import (
    _format_ollama_timing_stats,
    _prompt_to_ollama_messages,
    clean_llm_response,
)
from .llm.model_catalog import (
    _build_model_entries,
    _is_embedding_model,
    _select_default_model,
    format_model_label,
)

logger = logging.getLogger(__name__)

__all__ = [
    "LLMService",
    "_format_ollama_timing_stats",
    "_prompt_to_ollama_messages",
    "format_model_label",
]


class LLMService:
    """
    Handle communication with LLM providers (Ollama, Gemini)
    Provides text generation and conversational capabilities
    """

    def __init__(self, config: Config):
        self.config = config
        fallback_models, fallback_default = self._build_fallback_models()
        self._available_models: list[dict[str, str]] = fallback_models
        self._models_source: str = "fallback"
        self._default_model: str = fallback_default
        self._discovered_tags: set[str] = set()

    @property
    def default_model(self) -> str:
        return self._default_model

    def _build_fallback_models(self) -> tuple[list[dict[str, str]], str]:
        provider = getattr(self.config, "LLM_PROVIDER", "ollama")
        if provider != "ollama":
            return [{"id": "gemini", "label": "Gemini"}], "gemini"
        raw_map = (
            getattr(self.config, "MODEL_MAP", None)
            or getattr(self.config, "DEFAULT_MODEL_MAP", None)
            or Config.DEFAULT_MODEL_MAP
        )
        tags: list[str] = []
        seen: set[str] = set()
        for tag in raw_map.values():
            clean = tag.strip() if isinstance(tag, str) else ""
            if clean and clean not in seen:
                seen.add(clean)
                tags.append(clean)
        if not tags:
            tags = list(dict.fromkeys(Config.DEFAULT_MODEL_MAP.values()))
        return _build_model_entries([(tag, None) for tag in tags]), _select_default_model(tags)

    def discover_models(self) -> dict:
        """Query Ollama's GET /api/tags at startup (or refresh) with safe fallback."""
        provider = getattr(self.config, "LLM_PROVIDER", "ollama")
        if provider != "ollama":
            fallback_models, fallback_default = self._build_fallback_models()
            self._available_models = fallback_models
            self._models_source = "fallback"
            self._default_model = fallback_default
            self._discovered_tags = set()
            return self.get_models_payload()

        tags_url = derive_ollama_tags_url(getattr(self.config, "OLLAMA_URL", Config.OLLAMA_URL))
        timeout = getattr(self.config, "OLLAMA_TAGS_TIMEOUT", Config.OLLAMA_TAGS_TIMEOUT)
        try:
            response = requests.get(tags_url, timeout=timeout)
            response.raise_for_status()
            payload = response.json()
            raw_models = payload.get("models", []) if isinstance(payload, dict) else []
            if not isinstance(raw_models, list):
                raw_models = []

            tags: list[str] = []
            tag_details: list[tuple[str, Optional[dict]]] = []
            seen: set[str] = set()
            for item in raw_models:
                if not isinstance(item, dict):
                    continue
                raw_name = item.get("name") or item.get("model")
                if not isinstance(raw_name, str):
                    continue
                tag = raw_name.strip()
                if not tag or tag in seen or _is_embedding_model(tag):
                    continue
                seen.add(tag)
                tags.append(tag)
                details = item.get("details") if isinstance(item.get("details"), dict) else None
                tag_details.append((tag, details))

            if tags:
                self._available_models = _build_model_entries(tag_details)
                self._models_source = "ollama_tags"
                self._discovered_tags = set(tags)
                self._default_model = _select_default_model(tags)
                return self.get_models_payload()

            logger.warning(
                "Ollama %s returned no usable chat models; falling back to default model list.",
                tags_url,
            )
        except Exception as exc:
            logger.warning(
                "Could not discover Ollama models from %s (%s); falling back to default model list.",
                tags_url,
                exc,
            )

        fallback_models, fallback_default = self._build_fallback_models()
        self._available_models = fallback_models
        self._models_source = "fallback"
        self._default_model = fallback_default
        self._discovered_tags = set()
        return self.get_models_payload()

    def get_models_payload(self, refresh: bool = False) -> dict:
        """Return the /api/models JSON payload."""
        if refresh:
            return self.discover_models()
        return {
            "provider": getattr(self.config, "LLM_PROVIDER", "ollama"),
            "source": self._models_source,
            "default_model": self._default_model,
            "models": [dict(item) for item in self._available_models],
        }

    def resolve_model(self, model_key: Optional[str]) -> str:
        """Resolve a requested model key or full Ollama tag to a concrete model tag."""
        key = (model_key or "").strip() if isinstance(model_key, str) else ""
        if not key:
            return self._default_model
        if key in self._discovered_tags:
            return key
        model_map = getattr(self.config, "MODEL_MAP", None) or {}
        if key in model_map:
            mapped = model_map[key]
            if self._models_source != "ollama_tags" or mapped in self._discovered_tags:
                return mapped
            prefix = f"{key.lower()}:"
            for item in self._available_models:
                candidate = item["id"]
                if candidate.lower().startswith(prefix):
                    return candidate
            return mapped
        if ":" in key:
            return key
        return self._default_model

    def generate(self, prompt: str, model_key: Optional[str] = None) -> str:
        """Generate text using configured LLM provider, cleaned for HTML rendering."""
        if self.config.LLM_PROVIDER == "ollama":
            response = self._call_ollama(prompt, model_key)
        else:
            response = self._call_gemini(prompt)
        return self._clean_response(response)

    def _clean_response(self, response: str) -> str:
        """Remove markdown code blocks and convert markdown to HTML."""
        return clean_llm_response(response)

    def generate_raw(self, prompt: str, model_key: Optional[str] = None) -> str:
        """Generate text without any post-processing (no HTML conversion)."""
        if self.config.LLM_PROVIDER == "ollama":
            return self._call_ollama(prompt, model_key)
        return self._call_gemini(prompt)

    def _build_ollama_payload(
        self,
        model: str,
        messages: list,
        *,
        stream: bool,
        include_think: bool = False,
        tools: list | None = None,
    ) -> dict:
        """Build an Ollama /api/chat request payload with context/keep-alive tuning."""
        payload: dict = {
            "model": model,
            "messages": messages,
            "stream": stream,
        }
        if include_think:
            payload["think"] = getattr(self.config, "OLLAMA_THINK", Config.OLLAMA_THINK)
        if tools:
            payload["tools"] = tools

        raw_num_ctx = getattr(self.config, "OLLAMA_NUM_CTX", Config.OLLAMA_NUM_CTX)
        try:
            num_ctx = int(raw_num_ctx) if raw_num_ctx is not None else 0
        except (TypeError, ValueError):
            num_ctx = 0
        if num_ctx > 0:
            payload["options"] = {"num_ctx": num_ctx}

        keep_alive = getattr(self.config, "OLLAMA_KEEP_ALIVE", Config.OLLAMA_KEEP_ALIVE)
        if isinstance(keep_alive, str) and keep_alive.strip():
            payload["keep_alive"] = keep_alive.strip()

        return payload

    def chat_with_tools(
        self,
        messages: list,
        tools: list,
        model_key: Optional[str] = None,
    ) -> dict:
        """Send a multi-turn messages array to Ollama with optional tool schemas."""
        model = self.resolve_model(model_key)
        payload = self._build_ollama_payload(
            model,
            messages,
            stream=False,
            include_think=False,
            tools=tools,
        )

        try:
            start = time.time()
            response = requests.post(
                self.config.OLLAMA_URL,
                json=payload,
                timeout=self.config.LLM_TIMEOUT,
            )
            elapsed = time.time() - start
            print(f"[Ollama] chat_with_tools model='{model}' time={elapsed:.2f}s")
            if not response.ok:
                print(f"[ERROR] chat_with_tools HTTP {response.status_code}: {response.text[:500]}")
                response.raise_for_status()
            msg = response.json().get("message", {})
            return {
                "content": msg.get("content") or "",
                "tool_calls": msg.get("tool_calls") or [],
            }
        except requests.HTTPError:
            raise
        except Exception as e:
            print(f"[ERROR] chat_with_tools failed: {e}")
            return {"content": f"Sorry, I encountered an error: {e}", "tool_calls": []}

    def _call_ollama(self, prompt: str, model_key: Optional[str] = None) -> str:
        """Call Ollama /api/chat with NDJSON streaming, think toggle, and timeout handling."""
        model = self.resolve_model(model_key)
        timeout = getattr(self.config, "LLM_TIMEOUT", Config.LLM_TIMEOUT)
        messages = _prompt_to_ollama_messages(prompt)
        payload = self._build_ollama_payload(
            model,
            messages,
            stream=True,
            include_think=True,
        )

        response = None
        try:
            start_time = time.time()
            response = requests.post(
                self.config.OLLAMA_URL,
                json=payload,
                timeout=timeout,
                stream=True,
            )
            if getattr(response, "status_code", None) == 400 and "think" in payload:
                if hasattr(response, "close"):
                    response.close()
                payload.pop("think", None)
                response = requests.post(
                    self.config.OLLAMA_URL,
                    json=payload,
                    timeout=timeout,
                    stream=True,
                )

            response.raise_for_status()

            chunks: list[str] = []
            saw_stream_line = False
            timing_stats: Optional[dict] = None
            iter_lines = getattr(response, "iter_lines", None)
            if callable(iter_lines):
                for line in iter_lines(decode_unicode=True):
                    if not line:
                        continue
                    if isinstance(line, bytes):
                        line = line.decode("utf-8", errors="replace")
                    line = line.strip()
                    if not line:
                        continue
                    saw_stream_line = True
                    chunk = json.loads(line)
                    if not isinstance(chunk, dict):
                        continue
                    if chunk.get("error"):
                        raise RuntimeError(str(chunk["error"]))
                    if chunk.get("done"):
                        timing_stats = chunk
                    msg = chunk.get("message")
                    if isinstance(msg, dict):
                        content = msg.get("content")
                        if isinstance(content, str) and content:
                            chunks.append(content)

            if saw_stream_line:
                reply = "".join(chunks)
            else:
                data = response.json()
                reply = data["message"]["content"]
                if isinstance(data, dict):
                    timing_stats = data

            elapsed = time.time() - start_time
            timing_suffix = _format_ollama_timing_stats(timing_stats)
            print(f"[Ollama] Model '{model}' response time: {elapsed:.2f}s{timing_suffix}")
            return reply
        except requests.Timeout:
            return (
                f"Sorry, {model} timed out after {timeout}s while generating a response "
                f"(cold model load or long generation). Please try again in a moment or switch to a smaller model."
            )
        except Exception as e:
            return f"Sorry, {model} (Ollama) could not process your request. ({e})"
        finally:
            if response is not None and hasattr(response, "close"):
                response.close()

    def _call_gemini(self, prompt: str) -> str:
        """Call Gemini API."""
        if not self.config.GEMINI_API_KEY:
            return "Gemini API key not set. Please set GEMINI_API_KEY in your environment."

        try:
            response = requests.post(
                self.config.GEMINI_URL,
                headers={"Content-Type": "application/json"},
                params={"key": self.config.GEMINI_API_KEY},
                json={"contents": [{"role": "user", "parts": [{"text": prompt}]}]},
                timeout=self.config.GEMINI_TIMEOUT,
            )
            response.raise_for_status()
            reply = response.json()["candidates"][0]["content"]["parts"][0]["text"]

            if reply.strip().startswith("```") or "tool_code" in reply or "get_stock_info" in reply:
                return "I don't know. Please ask about information shown above or request a different stock."

            return reply
        except Exception as e:
            return f"Sorry, Gemini could not process your request. ({e})"

    def humanize_response(self, response_html: str, model_key: str = "llama3") -> str:
        """Make response more conversational using LLM while preserving HTML."""
        prompt = (
            "You are a helpful stock market assistant. Only use the information provided below, "
            "which comes from yfinance and internal agents. If you do not know the answer from the "
            "provided information, reply: 'I don't know.' Do not use any outside knowledge or make up answers. "
            "Rewrite the following stock analysis recommendations to sound more human, conversational, "
            "and friendly, but keep ALL the HTML tags and formatting EXACTLY as in the input. "
            "Do NOT remove, escape, or alter any HTML tags.\n\n"
            f"{response_html}"
        )

        result = self.generate(prompt, model_key)
        return result if result and not result.startswith("Sorry") else response_html
