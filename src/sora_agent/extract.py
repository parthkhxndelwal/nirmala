"""PDF -> typed Pydantic model, grounded in the document text."""

from __future__ import annotations

import asyncio
import json
import logging
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any, Generic, TypeVar

from pydantic import BaseModel, ValidationError

from . import grounding
from .documents import Document, DocumentSource, dedupe, join_pages, select_pages
from .errors import DocumentError, ExtractionError
from .llm.base import Completion, Image, LLMClient, acomplete
from .providers import EventTarget, NormalizeContext, PasswordSource, PostProcessor, emit
from .schema import FieldSpec, build_prompt, field_specs

logger = logging.getLogger("sora_agent.extract")

T = TypeVar("T", bound=BaseModel)

SYSTEM_PROMPT = (
    "You are a precise document data extraction engine. "
    "Return ONLY valid JSON. Never invent values that are not printed in the document."
)


@dataclass
class ExtractionResult(Generic[T]):
    """What :meth:`Extractor.extract` returns.

    ``data`` is the validated model (``None`` only if validation failed for a
    required field; see ``validation_errors``).  ``values`` holds the grounded,
    normalized values before validation and ``raw`` the model's reply as parsed.
    """

    data: T | None
    values: dict[str, Any]
    raw: dict[str, Any]
    document: Document
    document_text: str
    pages: list[int]
    mode: str
    model: str
    notes: dict[str, str] = field(default_factory=dict)
    validation_errors: list[dict[str, Any]] = field(default_factory=list)
    usage: dict[str, Any] = field(default_factory=dict)
    verdict: Any = None  #: set by :class:`sora_agent.Pipeline` / ``extract(..., rules=)``

    @property
    def ok(self) -> bool:
        return self.data is not None

    def to_dict(self) -> dict[str, Any]:
        return {
            "verdict": self.verdict.to_dict() if self.verdict is not None else None,
            "data": self.data.model_dump(mode="json") if self.data is not None else None,
            "values": json.loads(json.dumps(self.values, default=str)),
            "document": self.document.name,
            "pages": self.pages,
            "mode": self.mode,
            "model": self.model,
            "notes": self.notes,
            "validation_errors": self.validation_errors,
        }


@dataclass
class _Prepared:
    document: Document
    prompt: str
    images: list[Image]
    document_text: str
    pages: list[int]
    mode: str


class Extractor:
    """Configurable extraction engine.

    Args:
        llm: Any :class:`~sora_agent.llm.LLMClient`.  Defaults to
            :class:`~sora_agent.llm.OpenCodeClient` (spawns ``opencode serve``).
        vision_llm: Client/model used when a PDF has no text layer
            (defaults to *llm*).
        vision_model: Model id passed to the vision client, if different.
        max_pages: Text pages shown to the model (later pages are pulled in
            only for missing field ``hint`` patterns).
        max_chars: Character budget of the document text in the prompt.
        vision: Render scanned PDFs to images instead of failing.
        vision_pages: Pages rendered for the vision path.
        passwords: Candidate passwords (list, callable or
            :class:`~sora_agent.providers.PasswordProvider`).
        normalizers: :class:`~sora_agent.grounding.Normalizers` overrides.
        postprocessors: ``(record, document_text) -> record`` hooks run after
            normalization (derived fields, domain fixes).
        instructions: Extra prompt rules applied to every extraction.
        events: Event sink or callable receiving progress events.
    """

    def __init__(
        self,
        llm: LLMClient | None = None,
        *,
        vision_llm: LLMClient | None = None,
        vision_model: str | None = None,
        model: str | None = None,
        max_pages: int = 6,
        max_chars: int = 30000,
        extra_pages: int = 2,
        vision: bool = True,
        vision_pages: int = 5,
        passwords: PasswordSource = None,
        normalizers: grounding.Normalizers | None = None,
        postprocessors: Sequence[PostProcessor] = (),
        instructions: str | None = None,
        system_prompt: str = SYSTEM_PROMPT,
        events: EventTarget = None,
        timeout: float | None = None,
    ) -> None:
        self._llm = llm
        self._vision_llm = vision_llm
        self.model = model
        self.vision_model = vision_model
        self.max_pages = max_pages
        self.max_chars = max_chars
        self.extra_pages = extra_pages
        self.vision = vision
        self.vision_pages = vision_pages
        self.passwords = passwords
        self.normalizers = normalizers or grounding.Normalizers()
        self.postprocessors = list(postprocessors)
        self.instructions = instructions
        self.system_prompt = system_prompt
        self.events = events
        self.timeout = timeout

    # ── clients ───────────────────────────────────────────────────────────

    @property
    def llm(self) -> LLMClient:
        if self._llm is None:
            from .llm.opencode import OpenCodeClient

            self._llm = OpenCodeClient()
        return self._llm

    @property
    def vision_llm(self) -> LLMClient:
        return self._vision_llm or self.llm

    # ── public API ────────────────────────────────────────────────────────

    def extract(
        self, source: DocumentSource, schema: type[T], *, instructions: str | None = None
    ) -> ExtractionResult[T]:
        """Extract *schema* from one document (path, bytes, file or :class:`Document`)."""
        prepared = self._prepare(source, schema, instructions)
        completion = self._client(prepared).complete(prepared.prompt, **self._call_kwargs(prepared))
        return self._finish(prepared, completion, schema)

    async def aextract(
        self, source: DocumentSource, schema: type[T], *, instructions: str | None = None
    ) -> ExtractionResult[T]:
        """Async :meth:`extract`; document parsing runs in a worker thread."""
        prepared = await asyncio.to_thread(self._prepare, source, schema, instructions)
        completion = await acomplete(
            self._client(prepared), prepared.prompt, **self._call_kwargs(prepared)
        )
        return self._finish(prepared, completion, schema)

    def extract_best(
        self,
        sources: Iterable[DocumentSource],
        schema: type[T],
        *,
        target: str | None = None,
        instructions: str | None = None,
    ) -> ExtractionResult[T]:
        """Dedupe *sources*, pick the one that is the *target* document, extract it.

        *target* describes the document you want ("the insurance policy
        schedule", "the final invoice"); it defaults to the schema's docstring.
        Raises :class:`ExtractionError` when the selector is unsure.
        """
        documents = dedupe(Document.open(s) for s in sources)
        if not documents:
            raise ExtractionError("no documents given")
        chosen = (
            documents[0]
            if len(documents) == 1
            else self.select(documents, target or _describe(schema))
        )
        if chosen is None:
            raise ExtractionError(f"none of {len(documents)} documents was confidently the target")
        return self.extract(chosen, schema, instructions=instructions)

    def select(self, documents: Sequence[Document], target: str) -> Document | None:
        """Ask the model which of *documents* is *target*; ``None`` when uncertain."""
        prompt, images = self._selection_prompt(documents, target)
        reply = (
            self.llm.complete(
                prompt,
                system="You are a document classifier. Reply with only the filename or UNCERTAIN.",
                images=images,
                model=self.model,
                timeout=self.timeout,
            )
            .text.strip()
            .strip("`\"' .")
        )
        emit(self.events, "select.finished", answer=reply, candidates=[d.name for d in documents])
        return next((d for d in documents if d.name == reply), None)

    # ── internals ─────────────────────────────────────────────────────────

    def _client(self, prepared: _Prepared) -> LLMClient:
        return self.vision_llm if prepared.mode == "vision" else self.llm

    def _call_kwargs(self, prepared: _Prepared) -> dict[str, Any]:
        model = self.vision_model if prepared.mode == "vision" and self.vision_model else self.model
        return {
            "system": self.system_prompt,
            "images": prepared.images,
            "model": model,
            "timeout": self.timeout,
        }

    def _prepare(
        self, source: DocumentSource, schema: type[BaseModel], instructions: str | None
    ) -> _Prepared:
        document = Document.open(source)
        emit(self.events, "extract.started", document=document.name, schema=schema.__name__)
        broken = document.broken_reason()
        if broken:
            raise DocumentError(f"{document.name}: {broken}")
        document.unlock(self.passwords)
        specs = field_specs(schema)
        hints = [s.hint for s in specs if s.hint]
        all_pages = document.pages(
            max_text_pages=self.max_pages * 2 + self.extra_pages, max_chars=self.max_chars * 4
        )
        pages = select_pages(
            all_pages, max_pages=self.max_pages, hints=hints, extra_pages=self.extra_pages
        )
        merged = "\n\n".join(x for x in (self.instructions, instructions) if x) or None
        if pages:
            text = join_pages(pages, self.max_chars)
            prompt = build_prompt(schema, instructions=merged, document_text=text)
            emit(
                self.events, "extract.text", document=document.name, pages=[p.number for p in pages]
            )
            return _Prepared(document, prompt, [], text, [p.number for p in pages], "text")
        if not self.vision:
            raise ExtractionError(f"{document.name} has no text layer and vision is disabled")
        images = [
            Image(b64, name=f"page-{i + 1}.jpg")
            for i, b64 in enumerate(document.render_jpeg(self.vision_pages))
        ]
        if not images:
            raise ExtractionError(f"{document.name} has no pages to render")
        emit(self.events, "extract.vision", document=document.name, pages=len(images))
        prompt = build_prompt(schema, instructions=merged, document_text=None)
        return _Prepared(document, prompt, images, "", list(range(1, len(images) + 1)), "vision")

    def _finish(
        self, prepared: _Prepared, completion: Completion, schema: type[T]
    ) -> ExtractionResult[T]:
        raw = parse_json_object(completion.text)
        specs = field_specs(schema)
        values, notes = self.ground(raw, specs, prepared.document_text)
        for hook in self.postprocessors:
            values = hook(values, prepared.document_text)
        if not any(v not in (None, "", [], {}) for v in values.values()):
            raise ExtractionError(f"{prepared.document.name}: the model returned no field values")
        data, errors = _validate(schema, values, specs, notes)
        result = ExtractionResult(
            data=data,
            values=values,
            raw=raw,
            document=prepared.document,
            document_text=prepared.document_text,
            pages=prepared.pages,
            mode=prepared.mode,
            model=completion.model,
            notes=notes,
            validation_errors=errors,
            usage=completion.usage,
        )
        emit(
            self.events,
            "extract.finished",
            document=prepared.document.name,
            ok=result.ok,
            mode=prepared.mode,
        )
        return result

    def ground(
        self, raw: dict[str, Any], specs: Sequence[FieldSpec], document_text: str
    ) -> tuple[dict[str, Any], dict[str, str]]:
        """Apply choices, verbatim snapping and normalizers to a raw reply."""
        values: dict[str, Any] = {}
        notes: dict[str, str] = {}
        for spec in specs:
            value = raw.get(spec.name)
            if isinstance(value, str) and not value.strip():
                value = None
            if value is not None and spec.choices is not None:
                snapped = grounding.snap_choice(value, spec.choices)
                if snapped is None:
                    notes[spec.name] = f"{value!r} is not an allowed choice"
                value = snapped
            if isinstance(value, str) and spec.verbatim and document_text:
                printed = grounding.verbatim_with_prefixes(value, document_text, spec.prefixes)
                if printed is None:
                    notes[spec.name] = "not found verbatim in the document"
                else:
                    value = printed
            values[spec.name] = value
        for spec in specs:
            fn = self.normalizers.resolve(spec.name, spec.annotation, spec.normalize)
            value = values.get(spec.name)
            if fn is None or value is None:
                continue
            ctx = NormalizeContext(spec.name, document_text, values, spec.annotation)
            try:
                values[spec.name] = grounding.call_normalizer(fn, value, ctx)
            except Exception as exc:
                notes[spec.name] = f"normalizer failed: {exc}"
        return values, notes

    def _selection_prompt(
        self, documents: Sequence[Document], target: str
    ) -> tuple[str, list[Image]]:
        parts: list[str] = []
        images: list[Image] = []
        for doc in documents:
            try:
                doc.unlock(self.passwords)
                first = doc.pages(max_text_pages=1)
            except DocumentError as exc:
                parts.append(f"--- FILE: {doc.name} ---\n[unreadable: {exc}]")
                continue
            if first:
                parts.append(f"--- FILE: {doc.name} ---\n{first[0].text[:3000]}")
            else:
                parts.append(f"--- FILE: {doc.name} ---\n[scanned; first-page image attached]")
                try:
                    rendered = doc.render_jpeg(1)
                except DocumentError:
                    rendered = []
                images.extend(Image(b64, name=f"{doc.name}.jpg") for b64 in rendered)
        prompt = (
            f"Which ONE of these files is {target}? Reply with its exact filename, "
            "or UNCERTAIN if none clearly is.\n\n" + "\n\n".join(parts)
        )
        return prompt, images


def _describe(schema: type[BaseModel]) -> str:
    doc = (schema.__doc__ or "").strip().splitlines()
    return doc[0] if doc and doc[0] else f"the document that contains a {schema.__name__}"


def parse_json_object(text: str) -> dict[str, Any]:
    """The first JSON object in a model reply (markdown fences tolerated)."""
    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", (text or "").strip())
    match = re.search(r"\{.*\}", cleaned, re.DOTALL)
    candidate = match.group() if match else cleaned
    try:
        parsed = json.loads(candidate)
    except json.JSONDecodeError as exc:
        raise ExtractionError(f"model reply was not valid JSON: {exc}") from exc
    if not isinstance(parsed, dict):
        raise ExtractionError(f"model reply was not a JSON object (got {type(parsed).__name__})")
    return parsed


def _validate(
    schema: type[T], values: dict[str, Any], specs: Sequence[FieldSpec], notes: dict[str, str]
) -> tuple[T | None, list[dict[str, Any]]]:
    """Validate; drop invalid *optional* fields to ``None`` instead of failing the record."""
    try:
        return schema.model_validate(values), []
    except ValidationError as exc:
        errors: list[dict[str, Any]] = [dict(e) for e in exc.errors(include_url=False)]
    optional = {s.name for s in specs if not s.required}
    bad = {str(e["loc"][0]) for e in errors if e.get("loc")}
    if bad and bad <= optional:
        repaired = {k: (None if k in bad else v) for k, v in values.items()}
        for name in bad:
            notes.setdefault(name, f"dropped invalid value {values.get(name)!r}")
        try:
            return schema.model_validate(repaired), errors
        except ValidationError:
            pass
    return None, json.loads(json.dumps(errors, default=str))
