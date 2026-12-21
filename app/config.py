"""Environment-based configuration for RoutineMatch AI (cloud OpenAI-compatible + local Ollama)."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

import httpx
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


ROOT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT_DIR / "data"
FRONTEND_DIR = ROOT_DIR / "frontend"

_ollama_probe_cache: dict[str, Any] = {"checked_at": 0.0, "available": False, "model": None}
_OLLAMA_CACHE_TTL_SEC = 15.0


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(ROOT_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    routinematch_ai_mode: str = "auto"  # auto | llm | local
    llm_base_url: str = "https://openrouter.ai/api/v1"
    llm_api_key: str = Field(default="", repr=False, exclude=True)
    gemini_backup_keys: str = Field(default="", repr=False, exclude=True)
    llm_model: str = "openai/gpt-4o-mini"
    llm_timeout_seconds: float = 45.0

    # Local Ollama integration (auto-detected when cloud LLM_API_KEY is not set)
    ollama_enabled: bool = True
    ollama_base_url: str = "http://127.0.0.1:11434"
    ollama_model: str = "qwen2.5:3b"
    ollama_timeout_seconds: float = 65.0
    # Photo recognition. Empty means: take any installed model that can read images.
    ollama_vision_model: str = ""
    ollama_vision_timeout_seconds: float = 90.0

    # Optional Jira Cloud integration (REST API v3). Empty = offline local SQLite queue.
    jira_base_url: str = ""
    jira_email: str = Field(default="", repr=False, exclude=True)
    jira_api_token: str = Field(default="", repr=False, exclude=True)
    jira_project_key: str = "MSC"
    jira_timeout_seconds: float = 15.0

    host: str = "127.0.0.1"
    port: int = 8000

    @property
    def jira_configured(self) -> bool:
        return bool(
            self.jira_base_url.strip()
            and self.jira_email.strip()
            and self.jira_api_token.strip()
            and self.jira_project_key.strip()
        )

    @property
    def cloud_llm_configured(self) -> bool:
        return bool(self.llm_api_key and self.llm_api_key.strip())

    def detect_ollama_model(self, force: bool = False) -> str | None:
        """Check whether local Ollama is reachable and has a usable chat model installed."""
        if not self.ollama_enabled or self.routinematch_ai_mode == "local":
            return None
        now = time.monotonic()
        if not force and (now - _ollama_probe_cache["checked_at"]) < _OLLAMA_CACHE_TTL_SEC:
            return _ollama_probe_cache["model"] if _ollama_probe_cache["available"] else None

        chosen_model: str | None = None
        try:
            tags_url = self.ollama_base_url.rstrip("/") + "/api/tags"
            with httpx.Client(timeout=1.5) as client:
                resp = client.get(tags_url)
                if resp.status_code == 200:
                    models = [m.get("name", "") for m in resp.json().get("models", []) if m.get("name")]
                    if models:
                        preferred = self.ollama_model.strip()
                        if preferred in models:
                            chosen_model = preferred
                        else:
                            # Match prefix (e.g. qwen2.5:3b vs qwen2.5:3b-instruct) or fall back to first non-embed model
                            prefix_hit = next((m for m in models if m.startswith(preferred.split(":")[0])), None)
                            non_embed = [m for m in models if "embed" not in m.lower()]
                            chosen_model = prefix_hit or (non_embed[0] if non_embed else None)
        except Exception:
            chosen_model = None

        _ollama_probe_cache["checked_at"] = now
        _ollama_probe_cache["available"] = bool(chosen_model)
        _ollama_probe_cache["model"] = chosen_model
        return chosen_model

    def detect_vision_model(self) -> str | None:
        """Installed Ollama model that can read images, or None."""
        if not self.ollama_enabled:
            return None
        try:
            with httpx.Client(timeout=1.5) as client:
                models = client.get(self.ollama_base_url.rstrip("/") + "/api/tags").json().get("models", [])
        except (httpx.HTTPError, ValueError, AttributeError):
            return None
        names = [m.get("name", "") for m in models]
        if self.ollama_vision_model:
            return next((n for n in names if n.startswith(self.ollama_vision_model)), None)
        known = ("qwen2.5vl", "qwen3-vl", "minicpm-v", "llama3.2-vision", "gemma3", "granite3.2-vision", "llava", "moondream")
        return next((n for family in known for n in names if n.startswith(family)), None)

    def resolve_chat_llm(self, force_probe: bool = False) -> dict[str, Any]:
        """Resolve the active LLM provider for chat: cloud API key first, then local Ollama."""
        if self.routinematch_ai_mode == "local":
            return {"configured": False, "provider": "none", "base_url": "", "api_key": "", "model": None}

        if self.cloud_llm_configured:
            return {
                "configured": True,
                "provider": "cloud",
                "base_url": self.llm_base_url.rstrip("/"),
                "api_key": self.llm_api_key.strip(),
                "model": self.llm_model,
                "timeout": self.llm_timeout_seconds,
            }

        ollama_model = self.detect_ollama_model(force=force_probe)
        if ollama_model:
            return {
                "configured": True,
                "provider": "ollama",
                "base_url": self.ollama_base_url.rstrip("/") + "/v1",
                "api_key": "ollama",
                "model": ollama_model,
                "timeout": self.ollama_timeout_seconds,
            }

        return {"configured": False, "provider": "none", "base_url": "", "api_key": "", "model": None}

    @property
    def llm_configured(self) -> bool:
        return self.cloud_llm_configured or bool(self.detect_ollama_model())


settings = Settings()
