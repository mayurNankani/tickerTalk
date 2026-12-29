"""
Application Configuration
Centralized configuration management for the Flask application
"""

import os
from typing import Dict
from urllib.parse import urlsplit, urlunsplit
from dotenv import load_dotenv

# Load environment variables from config/.env file (doesn't override existing env vars)
load_dotenv(os.path.join(os.path.dirname(__file__), '..', 'config', '.env'), override=False)


def derive_ollama_tags_url(ollama_url: str) -> str:
    """Derive Ollama's GET /api/tags endpoint URL from a configured OLLAMA_URL."""
    raw = (ollama_url or '').strip() or 'http://localhost:11434/api/chat'
    parts = urlsplit(raw)
    path = (parts.path or '').rstrip('/')
    if '/api/' in path:
        prefix = path.split('/api/', 1)[0]
        new_path = f'{prefix}/api/tags'
    elif path.endswith('/api'):
        new_path = f'{path}/tags'
    else:
        new_path = f'{path}/api/tags' if path else '/api/tags'
    return urlunsplit((parts.scheme, parts.netloc, new_path, '', ''))


class Config:
    """Application configuration with environment variable support"""
    
    # Flask settings
    SECRET_KEY = os.getenv('FLASK_SECRET_KEY', 'replace-with-random-secret-key-in-production')
    DEBUG = os.getenv('FLASK_DEBUG', 'False').lower() == 'true'
    
    # LLM Provider settings
    LLM_PROVIDER = os.getenv('LLM_PROVIDER', 'ollama').lower()
    GEMINI_API_KEY = os.getenv('GEMINI_API_KEY')
    OLLAMA_URL = os.getenv('OLLAMA_URL', 'http://localhost:11434/api/chat')
    GEMINI_URL = 'https://generativelanguage.googleapis.com/v1beta/models/gemini-2.0-flash:generateContent'
    
    # Model mappings (fallback defaults when Ollama discovery is unavailable)
    DEFAULT_MODEL_MAP: Dict[str, str] = {
        'llama3': 'llama3:latest',
        'qwen3': 'qwen3.6:latest',
        'gemma3': 'gemma3:latest',
    }
    MODEL_MAP: Dict[str, str] = dict(DEFAULT_MODEL_MAP)
    
    # Timeouts & Ollama inference defaults
    LLM_TIMEOUT = int(os.getenv('LLM_TIMEOUT', '120'))
    GEMINI_TIMEOUT = int(os.getenv('GEMINI_TIMEOUT', '15'))
    OLLAMA_TAGS_TIMEOUT = float(os.getenv('OLLAMA_TAGS_TIMEOUT', '2.5'))
    OLLAMA_THINK = os.getenv('OLLAMA_THINK', 'false').lower() == 'true'
    OLLAMA_NUM_CTX = int(os.getenv('OLLAMA_NUM_CTX', '4096'))
    OLLAMA_KEEP_ALIVE = os.getenv('OLLAMA_KEEP_ALIVE', '5m')
    
    # Cache settings
    ENABLE_CACHE = os.getenv('ENABLE_CACHE', 'True').lower() == 'true'
    CACHE_TTL = int(os.getenv('CACHE_TTL', '300'))  # 5 minutes
    MARKET_OVERVIEW_PRELOAD = os.getenv('MARKET_OVERVIEW_PRELOAD', 'True').lower() == 'true'
    MARKET_OVERVIEW_CACHE_SECONDS = int(os.getenv('MARKET_OVERVIEW_CACHE_SECONDS', '120'))
    MARKET_OVERVIEW_REFRESH_SECONDS = int(os.getenv('MARKET_OVERVIEW_REFRESH_SECONDS', '90'))
    BUY_RECS_PRELOAD = os.getenv('BUY_RECS_PRELOAD', 'True').lower() == 'true'
    BUY_RECS_CACHE_SECONDS = int(os.getenv('BUY_RECS_CACHE_SECONDS', '900'))
    BUY_RECS_REFRESH_SECONDS = int(os.getenv('BUY_RECS_REFRESH_SECONDS', '900'))

    @classmethod
    def ollama_tags_url(cls, ollama_url: str | None = None) -> str:
        """Return the Ollama /api/tags URL derived from ollama_url or cls.OLLAMA_URL."""
        return derive_ollama_tags_url(ollama_url if ollama_url is not None else cls.OLLAMA_URL)
    
    @classmethod
    def validate(cls) -> bool:
        """Validate configuration"""
        if cls.LLM_PROVIDER == 'gemini' and not cls.GEMINI_API_KEY:
            print("Warning: GEMINI_API_KEY not set but LLM_PROVIDER is 'gemini'")
            return False
        return True
