"""Exceptions raised by nirmala."""

from __future__ import annotations


class NirmalaError(Exception):
    """Base class for every nirmala error."""


class DocumentError(NirmalaError):
    """A document could not be opened, read or rendered."""


class PasswordRequired(DocumentError):
    """The PDF is encrypted and no supplied password opened it."""

    def __init__(self, name: str, tried: int = 0) -> None:
        super().__init__(f"{name!r} is encrypted; {tried} candidate password(s) failed")
        self.name = name
        self.tried = tried


class LLMError(NirmalaError):
    """The language model backend failed or returned nothing usable."""


class ExtractionError(NirmalaError):
    """Extraction produced no usable fields (no silent fallback exists)."""
