"""Dual-mode LLM Adapter: deterministic MOCK (default for CI/pytest) + optional live OpenAI-compatible HTTP client.

Zero third-party dependencies (Python 3.9+ stdlib only). Set environment variables
`LLM_API_KEY`, `LLM_BASE_URL` (default: https://api.openai.com/v1), and `LLM_MODEL`
to switch from deterministic offline mode to live LLM generation.
"""
from __future__ import annotations

from dataclasses import dataclass
import json
import os
from typing import Dict, List, Optional
import urllib.error
import urllib.request


@dataclass(frozen=True)
class LLMResponse:
    content: str
    mode: str  # "mock" | "openai_compat"
    model: str
    prompt_tokens: int = 0
    completion_tokens: int = 0


class DualModeLLMAdapter:
    """Thin protocol adapter isolating business logic from vendor SDK drift."""

    def __init__(
        self,
        *,
        api_key: Optional[str] = None,
        base_url: Optional[str] = None,
        model: Optional[str] = None,
        timeout_seconds: float = 20.0,
    ) -> None:
        self.api_key = (api_key if api_key is not None else os.getenv("LLM_API_KEY", "")).strip()
        self.base_url = (
            base_url if base_url is not None else os.getenv("LLM_BASE_URL", "https://api.openai.com/v1")
        ).rstrip("/")
        self.model = (model if model is not None else os.getenv("LLM_MODEL", "gpt-4o-mini")).strip()
        self.timeout_seconds = timeout_seconds

    @property
    def is_live(self) -> bool:
        return bool(self.api_key)

    def complete(
        self,
        messages: List[Dict[str, str]],
        *,
        fallback_text: str,
        temperature: float = 0.0,
        max_tokens: int = 512,
    ) -> LLMResponse:
        if not self.is_live:
            return LLMResponse(content=fallback_text, mode="mock", model="deterministic-mock")

        payload = json.dumps(
            {
                "model": self.model,
                "messages": messages,
                "temperature": temperature,
                "max_tokens": max_tokens,
            }
        ).encode("utf-8")
        req = urllib.request.Request(
            f"{self.base_url}/chat/completions",
            data=payload,
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.api_key}",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_seconds) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except (urllib.error.URLError, TimeoutError, ValueError) as exc:
            raise RuntimeError(f"live LLM request failed: {exc}") from exc

        choices = data.get("choices") or []
        content = ""
        if choices and isinstance(choices[0], dict):
            msg = choices[0].get("message") or {}
            content = str(msg.get("content") or "").strip()
        usage = data.get("usage") or {}
        return LLMResponse(
            content=content or fallback_text,
            mode="openai_compat",
            model=str(data.get("model") or self.model),
            prompt_tokens=int(usage.get("prompt_tokens") or 0),
            completion_tokens=int(usage.get("completion_tokens") or 0),
        )
