"""
LLM Service
Business logic for Language Model interactions
"""

import json
import logging
import re
import time
import requests
from typing import Optional
from config import Config, derive_ollama_tags_url

logger = logging.getLogger(__name__)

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
        """
        Generate text using configured LLM provider
        
        Args:
            prompt: Input prompt text
            model_key: Model identifier from MODEL_MAP
            
        Returns:
            Generated text response (cleaned of markdown code blocks)
        """
        if self.config.LLM_PROVIDER == 'ollama':
            response = self._call_ollama(prompt, model_key)
        else:
            response = self._call_gemini(prompt)
        
        # Clean up markdown code blocks if present
        return self._clean_response(response)
    
    def _clean_response(self, response: str) -> str:
        """
        Remove markdown code blocks and convert markdown to HTML
        
        Args:
            response: Raw LLM response
            
        Returns:
            Cleaned response ready for HTML rendering
        """
        import re
        
        # Remove markdown code blocks: ```html ... ``` or ``` ... ```
        cleaned = re.sub(r'```(?:html)?\s*\n?(.*?)\n?```', r'\1', response, flags=re.DOTALL)
        
        # Remove any remaining backticks at start/end
        cleaned = cleaned.strip('`').strip()
        
        # Convert markdown formatting to HTML
        # Bold: **text** or __text__ -> <b>text</b>
        cleaned = re.sub(r'\*\*(.+?)\*\*', r'<b>\1</b>', cleaned)
        cleaned = re.sub(r'__(.+?)__', r'<b>\1</b>', cleaned)
        
        # Italic: *text* or _text_ -> <i>text</i> (but not within already bolded text)
        cleaned = re.sub(r'(?<!\*)\*(?!\*)(.+?)(?<!\*)\*(?!\*)', r'<i>\1</i>', cleaned)
        cleaned = re.sub(r'(?<!_)_(?!_)(.+?)(?<!_)_(?!_)', r'<i>\1</i>', cleaned)
        
        # Convert markdown lists to HTML lists
        # Detect unordered list blocks (lines starting with * or -)
        def convert_unordered_list(text):
            lines = text.split('\n')
            in_list = False
            result = []
            
            for line in lines:
                stripped = line.lstrip()
                # Check if line starts with * or - (markdown bullet)
                if re.match(r'^[\*\-]\s+', stripped):
                    if not in_list:
                        result.append('<ul>')
                        in_list = True
                    # Remove the bullet marker and wrap in <li>
                    item_text = re.sub(r'^[\*\-]\s+', '', stripped)
                    result.append(f'<li>{item_text}</li>')
                else:
                    if in_list:
                        result.append('</ul>')
                        in_list = False
                    result.append(line)
            
            # Close list if still open
            if in_list:
                result.append('</ul>')
            
            return '\n'.join(result)
        
        cleaned = convert_unordered_list(cleaned)
        
        # Remove excessive blank lines (more than 2 newlines becomes 1)
        cleaned = re.sub(r'\n\n+', '\n', cleaned)
        
        # Convert remaining newlines to spaces to join text naturally
        # But keep structure around lists
        cleaned = re.sub(r'(?<!</li>)(?<!</ul>)(?<!</ol>)\n(?!<ul>)(?!<ol>)(?!<li>)', ' ', cleaned)
        
        # Add <br> between major sections (after lists, before new content)
        cleaned = re.sub(r'(</ul>|</ol>)\s*(?=\w)', r'\1<br>', cleaned)
        
        # Clean up spaces around HTML tags only (not between words)
        cleaned = re.sub(r'\s*(</?(?:ul|ol|li|br)[^>]*>)\s*', r'\1', cleaned)
        
        return cleaned.strip()
    
    def generate_raw(self, prompt: str, model_key: Optional[str] = None) -> str:
        """Generate text without any post-processing (no HTML conversion).
        Use for classification/structured output calls where the response
        must not be modified."""
        if self.config.LLM_PROVIDER == 'ollama':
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
        """
        Send a multi-turn messages array to Ollama with optional tool schemas.

        Returns a dict:
          {
            "content": str,           # text content (may be empty if only tool calls)
            "tool_calls": [...],      # list of tool call dicts (may be empty)
          }
        """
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
        timeout = getattr(self.config, 'LLM_TIMEOUT', Config.LLM_TIMEOUT)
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
            if getattr(response, 'status_code', None) == 400 and 'think' in payload:
                if hasattr(response, 'close'):
                    response.close()
                payload.pop('think', None)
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
            iter_lines = getattr(response, 'iter_lines', None)
            if callable(iter_lines):
                for line in iter_lines(decode_unicode=True):
                    if not line:
                        continue
                    if isinstance(line, bytes):
                        line = line.decode('utf-8', errors='replace')
                    line = line.strip()
                    if not line:
                        continue
                    saw_stream_line = True
                    chunk = json.loads(line)
                    if not isinstance(chunk, dict):
                        continue
                    if chunk.get('error'):
                        raise RuntimeError(str(chunk['error']))
                    if chunk.get('done'):
                        timing_stats = chunk
                    msg = chunk.get('message')
                    if isinstance(msg, dict):
                        content = msg.get('content')
                        if isinstance(content, str) and content:
                            chunks.append(content)

            if saw_stream_line:
                reply = ''.join(chunks)
            else:
                data = response.json()
                reply = data['message']['content']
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
            if response is not None and hasattr(response, 'close'):
                response.close()
    
    def _call_gemini(self, prompt: str) -> str:
        """Call Gemini API"""
        if not self.config.GEMINI_API_KEY:
            return "Gemini API key not set. Please set GEMINI_API_KEY in your environment."
        
        try:
            response = requests.post(
                self.config.GEMINI_URL,
                headers={'Content-Type': 'application/json'},
                params={'key': self.config.GEMINI_API_KEY},
                json={
                    'contents': [{'role': 'user', 'parts': [{'text': prompt}]}]
                },
                timeout=self.config.GEMINI_TIMEOUT
            )
            response.raise_for_status()
            reply = response.json()['candidates'][0]['content']['parts'][0]['text']
            
            # Filter out code/tool responses
            if reply.strip().startswith('```') or 'tool_code' in reply or 'get_stock_info' in reply:
                return "I don't know. Please ask about information shown above or request a different stock."
            
            return reply
        except Exception as e:
            return f"Sorry, Gemini could not process your request. ({e})"
    
    def humanize_response(self, response_html: str, model_key: str = 'llama3') -> str:
        """
        Make response more conversational using LLM
        
        Args:
            response_html: Technical analysis HTML
            model_key: Model to use
            
        Returns:
            Humanized response maintaining HTML formatting
        """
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
