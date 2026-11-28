"""Extraction + decisions in one call, sync or async, one document or many."""

from __future__ import annotations

import asyncio
from collections.abc import Iterable, Sequence
from typing import Any, TypeVar

from pydantic import BaseModel

from .decisions import DecisionEngine, Gate, Judge, Rule
from .documents import DocumentSource
from .extract import ExtractionResult, Extractor
from .llm.base import LLMClient
from .providers import emit

T = TypeVar("T", bound=BaseModel)


class Pipeline:
    """An :class:`Extractor` followed by a :class:`DecisionEngine`.

    >>> pipe = Pipeline(rules=[...], gate=Gate(field=80, average=90))
    >>> result = pipe.run("policy.pdf", Policy)
    >>> result.data, result.verdict.decision
    """

    def __init__(
        self,
        extractor: Extractor | None = None,
        engine: DecisionEngine | None = None,
        *,
        rules: Iterable[Rule] = (),
        gate: Gate | None = None,
        judge: Judge | None = None,
        **extractor_options: Any,
    ) -> None:
        self.extractor = extractor or Extractor(**extractor_options)
        if engine is None and (rules or gate is not None):
            if judge is None and self.extractor._llm is not None:
                judge = Judge(self.extractor._llm)  # reuse the caller's backend
            engine = DecisionEngine(rules, gate=gate, judge=judge)
        self.engine = engine

    def run(self, source: DocumentSource, schema: type[T], **kwargs: Any) -> ExtractionResult[T]:
        result = self.extractor.extract(source, schema, **kwargs)
        if self.engine is not None and result.ok:
            result.verdict = self.engine.evaluate(result)
            emit(self.extractor.events, "decide.finished", decision=result.verdict.decision)
        return result

    async def arun(
        self, source: DocumentSource, schema: type[T], **kwargs: Any
    ) -> ExtractionResult[T]:
        result = await self.extractor.aextract(source, schema, **kwargs)
        if self.engine is not None and result.ok:
            result.verdict = await self.engine.aevaluate(result)
            emit(self.extractor.events, "decide.finished", decision=result.verdict.decision)
        return result

    def run_best(
        self, sources: Iterable[DocumentSource], schema: type[T], **kwargs: Any
    ) -> ExtractionResult[T]:
        result = self.extractor.extract_best(sources, schema, **kwargs)
        if self.engine is not None and result.ok:
            result.verdict = self.engine.evaluate(result)
        return result

    async def arun_many(
        self, sources: Sequence[DocumentSource], schema: type[T], *, concurrency: int = 4
    ) -> list[ExtractionResult[T] | BaseException]:
        """Run many documents concurrently; failures are returned, not raised."""
        limit = asyncio.Semaphore(max(1, concurrency))

        async def one(src: DocumentSource) -> ExtractionResult[T] | BaseException:
            async with limit:
                try:
                    return await self.arun(src, schema)
                except Exception as exc:
                    return exc

        return list(await asyncio.gather(*(one(s) for s in sources)))


def extract(
    source: DocumentSource,
    schema: type[T],
    *,
    llm: LLMClient | None = None,
    rules: Iterable[Rule] = (),
    gate: Gate | None = None,
    judge: Judge | None = None,
    **options: Any,
) -> ExtractionResult[T]:
    """One-call API: extract *schema* from *source*; verify when *rules* or *gate* are given."""
    return Pipeline(Extractor(llm, **options), rules=rules, gate=gate, judge=judge).run(
        source, schema
    )


async def aextract(
    source: DocumentSource,
    schema: type[T],
    *,
    llm: LLMClient | None = None,
    rules: Iterable[Rule] = (),
    gate: Gate | None = None,
    judge: Judge | None = None,
    **options: Any,
) -> ExtractionResult[T]:
    """Async :func:`extract`."""
    return await Pipeline(Extractor(llm, **options), rules=rules, gate=gate, judge=judge).arun(
        source, schema
    )
