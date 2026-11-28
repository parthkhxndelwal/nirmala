"""Extension points: plug your own infrastructure and domain logic into nirmala.

Every hook is a small :class:`typing.Protocol` *or* a plain callable, so an
application can supply a class, a function or a lambda.  nirmala never imports
your storage, CRM or cloud SDK — you hand it these objects instead.

=====================  ==========================================================
Hook                   Called for
=====================  ==========================================================
``PasswordProvider``   candidate passwords for an encrypted PDF
``EventSink``          progress events (stage started / finished / warning)
``Normalizer``         turning a raw LLM value into the value you store
``PostProcessor``      whole-record fixes after extraction (derived fields etc.)
=====================  ==========================================================
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable, Mapping
from typing import Any, Protocol, Union, runtime_checkable

logger = logging.getLogger("nirmala")


@runtime_checkable
class PasswordProvider(Protocol):
    """Yields candidate passwords for an encrypted document.

    ``document`` is the :class:`nirmala.Document` being opened; use its
    ``name``, ``sha256`` or ``metadata`` to look passwords up.
    """

    def passwords_for(self, document: Any) -> Iterable[str]: ...


PasswordSource = Union[PasswordProvider, Callable[[Any], Iterable[str]], Iterable[str], None]


def resolve_passwords(source: PasswordSource, document: Any) -> list[str]:
    """Return the candidate list from any accepted *source* shape."""
    if source is None:
        return []
    if isinstance(source, PasswordProvider):
        found = source.passwords_for(document)
    elif callable(source):
        found = source(document)
    else:
        found = source
    return [p for p in (found or []) if isinstance(p, str) and p]


@runtime_checkable
class EventSink(Protocol):
    """Receives pipeline events: ``emit("extract.started", {...})``."""

    def emit(self, event: str, data: Mapping[str, Any]) -> None: ...


EventTarget = Union[EventSink, Callable[[str, Mapping[str, Any]], None], None]


def emit(target: EventTarget, event: str, **data: Any) -> None:
    """Send *event* to *target*; a failing sink never breaks extraction."""
    if target is None:
        return
    try:
        if isinstance(target, EventSink):
            target.emit(event, data)
        else:
            target(event, data)
    except Exception:  # pragma: no cover - defensive
        logger.exception("nirmala event sink failed on %s", event)


#: ``(value, context) -> value``.  ``context`` carries ``field``, ``document_text``
#: and the full ``record`` so a normalizer can look at neighbouring fields.
Normalizer = Callable[[Any, "NormalizeContext"], Any]

#: ``(record, document_text) -> record``.  Runs after all normalizers.
PostProcessor = Callable[[dict, str], dict]


class NormalizeContext:
    """What a :data:`Normalizer` may look at besides the raw value."""

    __slots__ = ("field", "document_text", "record", "annotation")

    def __init__(
        self, field: str, document_text: str, record: Mapping[str, Any], annotation: Any
    ) -> None:
        self.field = field
        self.document_text = document_text
        self.record = record
        self.annotation = annotation
