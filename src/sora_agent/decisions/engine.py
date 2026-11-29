"""The decisions engine: rules + per-field confidence + a gate -> one Verdict."""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from .judge import Decision, Judge
from .rules import NLRule, Rule, RuleContext, evidence_for
from .verdict import Decision as VerdictKind
from .verdict import RuleOutcome, Verdict


@dataclass
class Gate:
    """Auto-approval thresholds (0-100).

    Every *critical* field must score at least ``field``; the mean over all
    scored fields must reach ``average``.  ``critical=None`` uses the fields
    marked ``field(..., critical=True)`` in the schema.
    """

    field: int = 80
    average: int = 90
    critical: Sequence[str] | None = None
    require_critical: bool = True


class DecisionEngine:
    """Evaluates an extraction and returns a :class:`Verdict`.

    Args:
        rules: Any mix of ``@rule`` functions, :class:`NLRule`, YAML rules.
        gate: Confidence thresholds; ``None`` skips confidence scoring.
        judge: Model judge for NL rules and confidence (OpenCode by default).
        trust_code_evidence: A value visibly printed in the document scores
            100 without asking the judge.
        ignore: Fields never scored (e.g. ones that are not applicable).

    Decision: any failed ``reject`` rule -> ``reject``; otherwise any failed
    ``block`` rule, gate miss or judge failure -> ``review``; else ``approve``.
    """

    def __init__(
        self,
        rules: Iterable[Rule] = (),
        *,
        gate: Gate | None = None,
        judge: Judge | None = None,
        trust_code_evidence: bool = True,
        ignore: Iterable[str] = (),
    ) -> None:
        self.rules = list(rules)
        self.gate = gate
        self._judge = judge
        self.trust_code_evidence = trust_code_evidence
        self.ignore = set(ignore)

    @property
    def judge(self) -> Judge:
        if self._judge is None:
            self._judge = Judge()
        return self._judge

    # ── public ────────────────────────────────────────────────────────────

    def evaluate(
        self,
        result: Any = None,
        *,
        values: Mapping[str, Any] | None = None,
        document_text: str | None = None,
        critical: Sequence[str] = (),
    ) -> Verdict:
        """Evaluate an :class:`~sora_agent.ExtractionResult` (or raw *values* + *document_text*)."""
        ctx, critical_fields = self._context(result, values, document_text, critical)
        outcomes, nl_rules = self._code_outcomes(ctx)
        questions, to_score = self._questions(ctx, nl_rules)
        decision = (
            self.judge.decide(self._state(ctx), questions) if questions else Decision(ok=True)
        )
        return self._verdict(ctx, outcomes, nl_rules, to_score, critical_fields, decision)

    async def aevaluate(
        self,
        result: Any = None,
        *,
        values: Mapping[str, Any] | None = None,
        document_text: str | None = None,
        critical: Sequence[str] = (),
    ) -> Verdict:
        ctx, critical_fields = self._context(result, values, document_text, critical)
        outcomes, nl_rules = self._code_outcomes(ctx)
        questions, to_score = self._questions(ctx, nl_rules)
        decision = (
            await self.judge.adecide(self._state(ctx), questions)
            if questions
            else Decision(ok=True)
        )
        return self._verdict(ctx, outcomes, nl_rules, to_score, critical_fields, decision)

    # ── steps ─────────────────────────────────────────────────────────────

    def _context(
        self,
        result: Any,
        values: Mapping[str, Any] | None,
        document_text: str | None,
        critical: Sequence[str],
    ) -> tuple[RuleContext, list[str]]:
        if result is not None:
            ctx = RuleContext(result.values, result.document_text, result.data, result)
            schema_critical = []
            if result.data is not None:
                from ..schema import field_specs

                schema_critical = [s.name for s in field_specs(type(result.data)) if s.critical]
        else:
            ctx = RuleContext(dict(values or {}), document_text or "")
            schema_critical = []
        if self.gate is not None and self.gate.critical is not None:
            critical_fields = list(self.gate.critical)
        else:
            critical_fields = list(critical) or schema_critical
        return ctx, [f for f in critical_fields if f not in self.ignore]

    def _code_outcomes(self, ctx: RuleContext) -> tuple[list[RuleOutcome], list[NLRule]]:
        outcomes: list[RuleOutcome] = []
        nl_rules: list[NLRule] = []
        for r in self.rules:
            if not r.applies(ctx):
                outcomes.append(r.outcome(None, "not applicable"))
            elif isinstance(r, NLRule):
                nl_rules.append(r)
            else:
                outcomes.append(r.check(ctx))
        return outcomes, nl_rules

    def _questions(
        self, ctx: RuleContext, nl_rules: Sequence[NLRule]
    ) -> tuple[dict[str, Any], dict[str, int]]:
        questions: dict[str, Any] = {f"rule.{r.name}": r.question() for r in nl_rules}
        pre_scored: dict[str, int] = {}
        if self.gate is not None:
            for name, value in ctx.values.items():
                if name in self.ignore or value in (None, "", [], {}):
                    continue
                if self.trust_code_evidence and evidence_for(value, ctx.document_text):
                    pre_scored[name] = 100
                    continue
                questions[f"conf.{name}"] = {
                    "type": "number",
                    "min": 0,
                    "max": 100,
                    "prompt": (
                        f"How confident are you (0-100) that the extracted value of {name!r} "
                        f"({json.dumps(value, default=str)}) is exactly what the document states?"
                    ),
                }
        return questions, pre_scored

    def _state(self, ctx: RuleContext) -> dict[str, Any]:
        return {"document_text": ctx.document_text, "extracted": dict(ctx.values)}

    def _verdict(
        self,
        ctx: RuleContext,
        outcomes: list[RuleOutcome],
        nl_rules: Sequence[NLRule],
        pre_scored: dict[str, int],
        critical: Sequence[str],
        decision: Decision,
    ) -> Verdict:
        for r in nl_rules:
            answer = decision.answers.get(f"rule.{r.name}")
            reason = decision.reasons.get(f"rule.{r.name}", "")
            if answer is None:  # fail closed: unanswered means not verified
                outcomes.append(
                    r.outcome(
                        False, reason or f"judge did not answer ({decision.error or 'no answer'})"
                    )
                )
            else:
                outcomes.append(r.outcome(bool(answer), reason))

        scores = dict(pre_scored)
        blockers: list[str] = []
        if self.gate is not None:
            for name, value in ctx.values.items():
                if name in self.ignore or name in scores or value in (None, "", [], {}):
                    continue
                answer = decision.answers.get(f"conf.{name}")
                scores[name] = int(round(answer)) if answer is not None else 0
            for name in critical:
                if ctx.values.get(name) in (None, "", [], {}):
                    if self.gate.require_critical:
                        blockers.append(f"{name}: missing")
                        scores.setdefault(name, 0)
                elif scores.get(name, 0) < self.gate.field:
                    blockers.append(f"{name}: confidence {scores.get(name, 0)} < {self.gate.field}")
        confidence = (
            int(round(sum(scores.values()) / len(scores)))
            if scores
            else (100 if self.gate is None else 0)
        )
        if self.gate is not None and confidence < self.gate.average:
            blockers.append(f"average confidence {confidence} < {self.gate.average}")
        if not decision.ok:
            blockers.append(f"judge unavailable: {decision.error}")

        failures = [o for o in outcomes if o.failed]
        blockers.extend(
            f"{o.rule}: {o.reason or 'failed'}"
            for o in failures
            if o.severity in ("block", "reject")
        )
        verdict: VerdictKind
        if any(o.severity == "reject" for o in failures):
            verdict = "reject"
        elif blockers:
            verdict = "review"
        else:
            verdict = "approve"
        return Verdict(verdict, confidence, scores, outcomes, blockers, decision.ok)
