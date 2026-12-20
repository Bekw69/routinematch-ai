"""Shared OpenAI-compatible transport for the routine agent and the chat."""
from __future__ import annotations

from typing import Any

import httpx

from app.config import settings


GEMINI_BASE = "https://generativelanguage.googleapis.com/v1beta/openai"


def complete(client: httpx.Client, base_url: str, api_key: str, payload: dict[str, Any]) -> dict:
    base = base_url.rstrip("/")
    keys = [api_key]
    body = dict(payload)
    if base == GEMINI_BASE:
        if api_key and api_key == settings.llm_api_key.strip():
            keys.extend(k.strip() for k in settings.gemini_backup_keys.split(",") if k.strip())
        if body["model"] in ("gemini-helium", "gemini-4-helium", "gemini-4-hydrogen"):
            body.pop("temperature", None)
            body["reasoning_effort"] = "low" if body["model"] == "gemini-4-hydrogen" else "minimal"
            if "max_tokens" in body:
                body["max_tokens"] = max(512, body["max_tokens"])

    keys = list(dict.fromkeys(keys))
    for index, key in enumerate(keys):
        resp = client.post(
            base + "/chat/completions",
            headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
            json=body,
        )
        if base == GEMINI_BASE and index + 1 < len(keys):
            if resp.status_code in (401, 403, 429):
                continue
            if resp.status_code == 400 and "API_KEY_INVALID" in resp.text:
                continue
        resp.raise_for_status()
        return resp.json()
    raise RuntimeError("Missing model configuration")
