"""Exceptions raised by sora_agent."""

from __future__ import annotations


class SoraError(Exception):
    """Base class for every sora error."""


class DocumentError(SoraError):
    """A document could not be opened, read or rendered."""


class PasswordRequired(DocumentError):
    """The PDF is encrypted and no supplied password opened it."""

    def __init__(self, name: str, tried: int = 0) -> None:
        super().__init__(f"{name!r} is encrypted; {tried} candidate password(s) failed")
        self.name = name
        self.tried = tried


class LLMError(SoraError):
    """The language model backend failed or returned nothing usable."""


class ExtractionError(SoraError):
    """Extraction produced no usable fields (no silent fallback exists)."""
