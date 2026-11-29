"""The judge: typed questions answered by a model, failing closed.

A *decision request* is a ``state`` (the evidence: document text and the
extracted values) plus a map of typed questions::

    {
      "premium_ok": {"type": "boolean", "prompt": "Is premium = base + GST?"},
      "conf.total": {"type": "number", "min": 0, "max": 100, "prompt": "..."},
      "doc_kind":   {"type": "choice", "choices": ["invoice", "receipt"], "prompt": "..."}
    }

:meth:`Judge.decide` returns only answers that match their declared type.
Any failure (backend down, unparseable reply, wrong type) leaves that answer
out, and callers treat a missing answer as "not verified" — no error path can
ever produce an approval.
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from ..errors import SoraError
from ..llm.base import LLMClient, acomplete

logger = logging.getLogger("sora_agent.judge")

JUDGE_SYSTEM = (
    "You are a strict verification judge. You answer typed questions about a document "
    "using ONLY the evidence in STATE. If the evidence does not clearly support a yes, "
    "answer false (or a low score). Return ONLY a JSON object: "
    '{"answers": {"<question id>": <value>, ...}, "reasons": {"<question id>": "<short reason>"}}.'
)


@dataclass
class Decision:
    """A judge reply."""

    ok: bool
    answers: dict[str, Any] = field(default_factory=dict)
    reasons: dict[str, str] = field(default_factory=dict)
    error: str | None = None
    model: str = ""
    latency_ms: int = 0


class Judge:
    """Answers typed questions with any :class:`~sora_agent.llm.LLMClient`.

    Defaults to :class:`~sora_agent.llm.OpenCodeClient`, so the judge can run on a
    different (often stronger) model than extraction: ``Judge(model="opencode-go/qwen4-max")``.
    """

    def __init__(
        self,
        llm: LLMClient | None = None,
        *,
        model: str | None = None,
        timeout: float | None = 60.0,
        max_state_chars: int = 60000,
    ) -> None:
        self._llm = llm
        self.model = model
        self.timeout = timeout
        self.max_state_chars = max_state_chars

    @property
    def llm(self) -> LLMClient:
        if self._llm is None:
            from ..llm.opencode import OpenCodeClient

            self._llm = OpenCodeClient()
        return self._llm

    def _prompt(self, state: Any, questions: Mapping[str, Mapping[str, Any]]) -> str:
        state_text = (
            state if isinstance(state, str) else json.dumps(state, default=str, ensure_ascii=False)
        )
        if len(state_text) > self.max_state_chars:
            state_text = state_text[: self.max_state_chars] + "\n[TRUNCATED]"
        return f"STATE:\n{state_text}\n\nQUESTIONS:\n{json.dumps(questions, ensure_ascii=False, indent=1)}"

    def decide(self, state: Any, questions: Mapping[str, Mapping[str, Any]]) -> Decision:
        if not questions:
            return Decision(ok=True)
        started = time.monotonic()
        try:
            completion = self.llm.complete(
                self._prompt(state, questions),
                system=JUDGE_SYSTEM,
                model=self.model,
                timeout=self.timeout,
            )
        except Exception as exc:  # fail closed
            logger.warning("judge call failed: %s", exc)
            return Decision(ok=False, error=str(exc))
        return _parse(completion.text, questions, completion.model, started)

    async def adecide(self, state: Any, questions: Mapping[str, Mapping[str, Any]]) -> Decision:
        if not questions:
            return Decision(ok=True)
        started = time.monotonic()
        try:
            completion = await acomplete(
                self.llm,
                self._prompt(state, questions),
                system=JUDGE_SYSTEM,
                model=self.model,
                timeout=self.timeout,
            )
        except Exception as exc:
            logger.warning("judge call failed: %s", exc)
            return Decision(ok=False, error=str(exc))
        return _parse(completion.text, questions, completion.model, started)


def _parse(
    text: str, questions: Mapping[str, Mapping[str, Any]], model: str, started: float
) -> Decision:
    from ..extract import parse_json_object

    latency = max(0, int((time.monotonic() - started) * 1000))
    try:
        body = parse_json_object(text)
    except SoraError as exc:
        return Decision(ok=False, error=str(exc), model=model, latency_ms=latency)
    answers_obj = body.get("answers")
    raw_answers: dict[str, Any] = answers_obj if isinstance(answers_obj, dict) else body
    reasons_obj = body.get("reasons")
    reasons: dict[str, Any] = reasons_obj if isinstance(reasons_obj, dict) else {}
    answers: dict[str, Any] = {}
    for qid, spec in questions.items():
        value = coerce_answer(raw_answers.get(qid), spec)
        if value is not None:
            answers[qid] = value
    return Decision(
        ok=True,
        answers=answers,
        reasons={k: str(v) for k, v in reasons.items() if k in questions},
        model=model,
        latency_ms=latency,
    )


def coerce_answer(value: Any, spec: Mapping[str, Any]) -> Any:
    """*value* if it matches the question's type, else ``None`` (= unanswered)."""
    kind = spec.get("type")
    if kind == "boolean":
        if isinstance(value, bool):
            return value
        if isinstance(value, str) and value.strip().lower() in {"true", "yes", "false", "no"}:
            return value.strip().lower() in {"true", "yes"}
        return None
    if kind == "number":
        if isinstance(value, bool) or value is None:
            return None
        try:
            number = float(value)
        except (TypeError, ValueError):
            return None
        lo, hi = spec.get("min"), spec.get("max")
        if (lo is not None and number < lo) or (hi is not None and number > hi):
            return None
        return number
    if kind == "choice":
        choices = list(spec.get("choices") or [])
        return value if value in choices else None
    if kind == "text":
        return str(value) if value is not None else None
    return None
