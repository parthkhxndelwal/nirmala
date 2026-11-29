"""Model backends. :class:`OpenCodeClient` is the default."""

from .base import Completion, Image, LLMClient, acomplete
from .openai_compat import OpenAICompatibleClient
from .opencode import DEFAULT_MODEL, OpenCodeClient

__all__ = [
    "Completion",
    "DEFAULT_MODEL",
    "Image",
    "LLMClient",
    "OpenAICompatibleClient",
    "OpenCodeClient",
    "acomplete",
]
