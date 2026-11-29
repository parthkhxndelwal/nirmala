from decimal import Decimal

import pytest
from pydantic import BaseModel

import sora_agent
from sora_agent import DecisionEngine, Gate, Judge, NLRule, field, rule, rules_from_config
from sora_agent.decisions import compile_expr, evidence_for, load_rules
from sora_agent.decisions.judge import coerce_answer
from sora_agent.decisions.rules import RuleContext
from sora_agent.testing import FakeLLM

DOC = "Invoice No: INV-9\nDate: 14/03/2026\nSubtotal 100.00\nGST 18.00\nTotal 118.00"


class Bill(BaseModel):
    number: str = field("n", verbatim=True, critical=True)
    subtotal: Decimal | None = field("s")
    gst: Decimal | None = field("g")
    total: Decimal | None = field("t", critical=True)
    kind: str | None = field("k")


def ctx(**values):
    return RuleContext(values, DOC)


def test_function_rule_returns_and_when():
    @rule(field="total", when="kind == 'tax'")
    def total_adds_up(c):
        "total must equal subtotal + gst"
        return c["subtotal"] + c["gst"] == c["total"]

    assert total_adds_up.check(ctx(subtotal=100, gst=18, total=118, kind="tax")).passed is True
    bad = total_adds_up.check(ctx(subtotal=100, gst=18, total=120, kind="tax"))
    assert bad.passed is False and bad.reason == "total must equal subtotal + gst"
    assert not total_adds_up.applies(ctx(kind="other"))


def test_function_rule_tuple_none_and_exception():
    assert rule(lambda c: (False, "nope")).check(ctx()).reason == "nope"
    assert rule(lambda c: None).check(ctx()).passed is None
    boom = rule(lambda c: 1 / 0, name="boom").check(ctx())
    assert boom.passed is False and "ZeroDivisionError" in boom.reason


def test_expressions_are_safe_and_useful():
    assert compile_expr("diff(subtotal + gst, total) < 0.01")(ctx(subtotal=100, gst=18, total=118))
    assert compile_expr("present(number) and matches(number, '^INV')")(ctx(number="INV-9"))
    assert compile_expr("printed(number)")(ctx(number="inv-9"))
    assert compile_expr("missing > 0")(ctx()) is False
    assert compile_expr("kind in ['a', 'b']")(ctx(kind="a"))
    for evil in ["__import__('os')", "number.__class__", "(lambda: 1)()", "open('x')"]:
        with pytest.raises(ValueError):
            compile_expr(evil)


def test_evidence_for():
    from datetime import date

    assert evidence_for(Decimal("118.00"), DOC) and evidence_for(118, DOC)
    assert evidence_for(date(2026, 3, 14), DOC)
    assert evidence_for("inv-9", DOC)
    assert not evidence_for(Decimal("999"), DOC) and not evidence_for(None, DOC)


def test_yaml_rules(tmp_path):
    path = tmp_path / "rules.yaml"
    path.write_text(
        "rules:\n"
        "  - name: total_positive\n    require: total > 0\n    severity: reject\n"
        "  - name: math\n    judge: Total equals subtotal plus GST\n    field: total\n",
        encoding="utf-8",
    )
    rules = load_rules(path)
    assert [r.name for r in rules] == ["total_positive", "math"]
    assert isinstance(rules[1], NLRule) and rules[0].severity == "reject"
    with pytest.raises(ValueError):
        rules_from_config([{"name": "x"}])
    with pytest.raises(ValueError):
        rules_from_config([{"name": "x", "require": "a", "severity": "loud"}])


def judge_reply(answers, reasons=None):
    return FakeLLM([{"answers": answers, "reasons": reasons or {}}])


def test_gate_approves_when_evidence_is_printed():
    engine = DecisionEngine(gate=Gate(field=80, average=90), judge=Judge(FakeLLM([])))
    verdict = engine.evaluate(
        values={"number": "INV-9", "total": Decimal("118.00")},
        document_text=DOC,
        critical=["number", "total"],
    )
    assert verdict.decision == "approve" and verdict.confidence == 100


def test_gate_asks_judge_for_unprinted_values_and_reviews_low_scores():
    llm = judge_reply({"conf.total": 40})
    engine = DecisionEngine(gate=Gate(field=80, average=90), judge=Judge(llm))
    verdict = engine.evaluate(
        values={"number": "INV-9", "total": Decimal("120")},
        document_text=DOC,
        critical=["number", "total"],
    )
    assert verdict.decision == "review"
    assert verdict.field_confidence == {"number": 100, "total": 40}
    assert any("total: confidence 40" in b for b in verdict.blockers)
    assert "conf.total" in llm.calls[0]["prompt"] and "conf.number" not in llm.calls[0]["prompt"]


def test_missing_critical_field_blocks():
    engine = DecisionEngine(gate=Gate(), judge=Judge(FakeLLM([])))
    verdict = engine.evaluate(
        values={"number": "INV-9", "total": None}, document_text=DOC, critical=["total"]
    )
    assert verdict.decision == "review" and "total: missing" in verdict.blockers


def test_nl_rules_batched_and_reject_severity():
    llm = judge_reply(
        {"rule.math": True, "rule.no_discount": False},
        {"rule.no_discount": "a discount is printed"},
    )
    rules = [
        NLRule("Total equals subtotal plus GST", name="math"),
        NLRule("No discount applies", name="no_discount", severity="reject"),
    ]
    verdict = DecisionEngine(rules, judge=Judge(llm)).evaluate(
        values={"total": 118}, document_text=DOC
    )
    assert len(llm.calls) == 1
    assert verdict.decision == "reject"
    assert verdict.failures[0].reason == "a discount is printed"


def test_judge_failure_fails_closed():
    class Down:
        def complete(self, *a, **k):
            raise RuntimeError("backend down")

    rules = [NLRule("anything", name="x")]
    verdict = DecisionEngine(rules, gate=Gate(), judge=Judge(Down())).evaluate(
        values={"total": 999}, document_text=DOC
    )
    assert verdict.decision == "review" and not verdict.judge_ok
    assert verdict.field_confidence == {"total": 0}


def test_warn_rules_do_not_block():
    verdict = DecisionEngine([rule(lambda c: False, name="soft", severity="warn")]).evaluate(
        values={"a": 1}
    )
    assert verdict.decision == "approve" and verdict.failures[0].rule == "soft"


def test_coerce_answer():
    assert coerce_answer("yes", {"type": "boolean"}) is True
    assert coerce_answer(150, {"type": "number", "min": 0, "max": 100}) is None
    assert coerce_answer("b", {"type": "choice", "choices": ["a"]}) is None
    assert coerce_answer(True, {"type": "number"}) is None


def test_pipeline_end_to_end_uses_schema_critical_fields(invoice_pdf):
    llm = FakeLLM([{"number": "INV-2026-0042", "total": "1,18,000.00"}])
    result = sora_agent.extract(invoice_pdf, Bill, llm=llm, gate=Gate(field=80, average=90))
    assert result.verdict.decision == "approve"
    assert set(result.verdict.field_confidence) == {"number", "total"}


async def test_async_pipeline(invoice_pdf):
    llm = FakeLLM([{"number": "INV-2026-0042", "total": "999"}, {"answers": {"conf.total": 10}}])
    result = await sora_agent.aextract(invoice_pdf, Bill, llm=llm, gate=Gate())
    assert result.verdict.decision == "review"


async def test_arun_many_collects_errors(invoice_pdf):
    pipe = sora_agent.Pipeline(llm=FakeLLM(lambda p, i: {"number": "INV-2026-0042"}))
    results = await pipe.arun_many([invoice_pdf, b"not a pdf"], Bill, concurrency=2)
    assert results[0].data.number == "INV-2026-0042"
    assert isinstance(results[1], sora_agent.DocumentError)
