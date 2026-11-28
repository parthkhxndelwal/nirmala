"""The one interface nirmala needs from a language model."""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Protocol, runtime_checkable


@dataclass(frozen=True)
class Image:
    """An image sent with a prompt (base64 payload, no ``data:`` prefix)."""

    data_b64: str
    mime: str = "image/jpeg"
    name: str = "page.jpg"

    @property
    def data_uri(self) -> str:
        return f"data:{self.mime};base64,{self.data_b64}"


@dataclass
class Completion:
    """A model reply."""

    text: str
    model: str = ""
    usage: dict = field(default_factory=dict)


@runtime_checkable
class LLMClient(Protocol):
    """Anything that turns a prompt (plus optional images) into text.

    Implement ``complete``; ``acomplete`` is optional (nirmala falls back to
    running ``complete`` in a worker thread).
    """

    def complete(
        self,
        prompt: str,
        *,
        system: str | None = None,
        images: Sequence[Image] = (),
        model: str | None = None,
        timeout: float | None = None,
    ) -> Completion: ...


async def acomplete(client: LLMClient, prompt: str, **kwargs) -> Completion:
    """Call ``client.acomplete`` when it exists, else ``complete`` in a thread."""
    native = getattr(client, "acomplete", None)
    if native is not None:
        return await native(prompt, **kwargs)
    return await asyncio.to_thread(client.complete, prompt, **kwargs)
