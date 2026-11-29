"""Test helpers: a scripted LLM so your tests never call a real model."""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from typing import Any

from .llm.base import Completion, Image


class FakeLLM:
    """An :class:`~sora_agent.llm.LLMClient` that replies from a script.

    ``replies`` may be strings, dicts (sent as JSON) or a callable
    ``(prompt, images) -> str | dict``.  Every call is recorded in ``calls``.

    >>> llm = FakeLLM([{"number": "INV-1"}])
    """

    def __init__(self, replies: Sequence[Any] | Callable[[str, Sequence[Image]], Any] = ()) -> None:
        self._replies = replies
        self._index = 0
        self.calls: list[dict[str, Any]] = []

    def complete(
        self,
        prompt: str,
        *,
        system: str | None = None,
        images: Sequence[Image] = (),
        model: str | None = None,
        timeout: float | None = None,
    ) -> Completion:
        self.calls.append(
            {"prompt": prompt, "system": system, "images": list(images), "model": model}
        )
        if callable(self._replies):
            reply = self._replies(prompt, images)
        else:
            if self._index >= len(self._replies):
                raise AssertionError(f"FakeLLM ran out of replies after {self._index} call(s)")
            reply = self._replies[self._index]
            self._index += 1
        text = reply if isinstance(reply, str) else json.dumps(reply, default=str)
        return Completion(text, model=model or "fake")
