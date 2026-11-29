"""Results produced by the decisions engine."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Literal

Decision = Literal["approve", "review", "reject"]
Severity = Literal["reject", "block", "warn"]


@dataclass
class RuleOutcome:
    """One rule's result.

    ``passed`` is ``None`` when the rule did not apply (its ``when`` was false)
    or could not be evaluated; ``severity`` decides what a failure does:
    ``reject`` rejects, ``block`` sends to review, ``warn`` only records.
    """

    rule: str
    passed: bool | None
    reason: str = ""
    field: str | None = None
    severity: Severity = "block"
    kind: str = "code"
    score: int | None = None

    @property
    def failed(self) -> bool:
        return self.passed is False


@dataclass
class Verdict:
    """The engine's decision about one extraction."""

    decision: Decision
    confidence: int
    field_confidence: dict[str, int] = field(default_factory=dict)
    outcomes: list[RuleOutcome] = field(default_factory=list)
    blockers: list[str] = field(default_factory=list)
    judge_ok: bool = True

    @property
    def approved(self) -> bool:
        return self.decision == "approve"

    @property
    def failures(self) -> list[RuleOutcome]:
        return [o for o in self.outcomes if o.failed]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
