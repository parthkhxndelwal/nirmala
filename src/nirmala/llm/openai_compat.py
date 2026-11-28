"""Direct OpenAI-compatible backend (OpenRouter, vLLM, Ollama, LM Studio...).

For environments where running ``opencode serve`` is not possible (serverless
functions, locked-down containers).  Standard library only.
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from collections.abc import Sequence
from typing import Any

from ..errors import LLMError
from .base import Completion, Image

_RETRYABLE = {408, 409, 425, 429, 500, 502, 503, 504, 520, 522, 524, 529}


class OpenAICompatibleClient:
    """POSTs to ``{base_url}/v1/chat/completions``.

    Args:
        model: Model id understood by the endpoint.
        base_url: API root (``OPENAI_BASE_URL``); ``/v1/chat/completions`` is appended.
        api_key: Bearer token (``OPENAI_API_KEY``).
        retries: Extra attempts on timeouts and retryable HTTP statuses.
        extra_body: Merged into every request (e.g. ``{"reasoning": {"effort": "high"}}``).
    """

    def __init__(
        self,
        model: str,
        *,
        base_url: str | None = None,
        api_key: str | None = None,
        timeout: float = 90.0,
        retries: int = 1,
        temperature: float | None = 0.1,
        extra_body: dict[str, Any] | None = None,
    ) -> None:
        self.model = model
        self.base_url = (
            base_url or os.getenv("OPENAI_BASE_URL") or "https://api.openai.com"
        ).rstrip("/")
        self.api_key = api_key if api_key is not None else os.getenv("OPENAI_API_KEY", "")
        self.timeout = timeout
        self.retries = max(0, retries)
        self.temperature = temperature
        self.extra_body = dict(extra_body or {})

    def complete(
        self,
        prompt: str,
        *,
        system: str | None = None,
        images: Sequence[Image] = (),
        model: str | None = None,
        timeout: float | None = None,
    ) -> Completion:
        content: Any = prompt
        if images:
            content = [{"type": "text", "text": prompt}] + [
                {"type": "image_url", "image_url": {"url": img.data_uri}} for img in images
            ]
        messages = ([{"role": "system", "content": system}] if system else []) + [
            {"role": "user", "content": content}
        ]
        payload: dict[str, Any] = {
            "model": model or self.model,
            "messages": messages,
            **self.extra_body,
        }
        if self.temperature is not None:
            payload.setdefault("temperature", self.temperature)
        body = self._post(payload, timeout or self.timeout)
        try:
            text = body["choices"][0]["message"]["content"] or ""
        except (KeyError, IndexError, TypeError) as exc:
            raise LLMError(f"unexpected chat completion body: {str(body)[:300]}") from exc
        return Completion(
            text, model=str(body.get("model") or payload["model"]), usage=body.get("usage") or {}
        )

    def _post(self, payload: dict, timeout: float) -> dict:
        req = urllib.request.Request(
            f"{self.base_url}/v1/chat/completions",
            data=json.dumps(payload).encode(),
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.api_key}",
                "User-Agent": "nirmala",
            },
            method="POST",
        )
        for attempt in range(self.retries + 1):
            try:
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    return json.loads(resp.read().decode())
            except urllib.error.HTTPError as exc:
                if attempt < self.retries and exc.code in _RETRYABLE:
                    time.sleep(2.0 * (attempt + 1))
                    continue
                raise LLMError(f"chat completion failed: HTTP {exc.code}") from exc
            except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
                if attempt < self.retries:
                    time.sleep(2.0 * (attempt + 1))
                    continue
                raise LLMError(f"chat completion failed: {exc}") from exc
        raise LLMError("unreachable")  # pragma: no cover
