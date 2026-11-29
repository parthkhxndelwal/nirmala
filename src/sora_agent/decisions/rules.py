"""Rules: Python decorators, natural-language checks and declarative YAML.

All three produce :class:`~sora_agent.decisions.RuleOutcome` objects and can be
mixed freely in one :class:`~sora_agent.decisions.DecisionEngine`.
"""

from __future__ import annotations

import ast
import operator
import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

from .. import grounding
from .verdict import RuleOutcome, Severity


@dataclass
class RuleContext:
    """What every rule sees."""

    values: Mapping[str, Any]
    document_text: str
    data: Any = None
    result: Any = None

    def __getitem__(self, key: str) -> Any:
        return self.values.get(key)

    def get(self, key: str, default: Any = None) -> Any:
        value = self.values.get(key)
        return default if value is None else value

    def printed(self, value: Any) -> bool:
        """True when *value* (string, number or date) appears in the document."""
        return evidence_for(value, self.document_text)


def evidence_for(value: Any, text: str) -> bool:
    """Code-level support check: is *value* visibly printed in *text*?"""
    if value is None or not text:
        return False
    if isinstance(value, date):
        compact = re.sub(r"\s+", " ", text).lower()
        return any(s.lower() in compact for s in grounding.date_spellings(value))
    if isinstance(value, (int, float, Decimal)) and not isinstance(value, bool):
        target = Decimal(str(value))
        for token in re.findall(r"[\d][\d,]*(?:\.\d+)?", text):
            parsed = grounding.parse_number(token)
            if parsed is not None and parsed == target:
                return True
        return False
    if isinstance(value, str):
        return grounding.verbatim_match(value, text) is not None
    return False


class Rule:
    """Base class. Subclass and implement :meth:`check`, or use :func:`rule`."""

    name: str = "rule"
    field: str | None = None
    severity: Severity = "block"
    kind: str = "code"

    def applies(self, ctx: RuleContext) -> bool:
        return True

    def check(self, ctx: RuleContext) -> RuleOutcome:  # pragma: no cover - abstract
        raise NotImplementedError

    def outcome(
        self, passed: bool | None, reason: str = "", score: int | None = None
    ) -> RuleOutcome:
        return RuleOutcome(self.name, passed, reason, self.field, self.severity, self.kind, score)


class FunctionRule(Rule):
    """Wraps a ``fn(ctx)`` returning ``bool``, ``(bool, reason)``, ``None`` or a RuleOutcome."""

    def __init__(
        self,
        fn: Callable[[RuleContext], Any],
        *,
        name: str | None = None,
        field: str | None = None,
        severity: Severity = "block",
        when: Callable[[RuleContext], bool] | str | None = None,
        message: str | None = None,
    ) -> None:
        self.fn = fn
        self.name = name or fn.__name__
        self.field = field
        self.severity = severity
        doc_lines = (fn.__doc__ or "").strip().splitlines()
        self.message = message or (doc_lines[0] if doc_lines else "")
        self._when = compile_expr(when) if isinstance(when, str) else when

    def applies(self, ctx: RuleContext) -> bool:
        return True if self._when is None else bool(self._when(ctx))

    def check(self, ctx: RuleContext) -> RuleOutcome:
        try:
            result = self.fn(ctx)
        except Exception as exc:
            return self.outcome(False, f"rule raised {type(exc).__name__}: {exc}")
        if isinstance(result, RuleOutcome):
            return result
        if result is None:
            return self.outcome(None, "not applicable")
        if isinstance(result, tuple):
            passed, reason = result
            return self.outcome(bool(passed), str(reason))
        return self.outcome(bool(result), "" if result else (self.message or "check failed"))


def rule(
    fn: Callable[[RuleContext], Any] | None = None,
    *,
    name: str | None = None,
    field: str | None = None,
    severity: Severity = "block",
    when: Callable[[RuleContext], bool] | str | None = None,
    message: str | None = None,
) -> Any:
    """Decorator turning a function into a :class:`Rule`.

    .. code-block:: python

        @rule(field="total", when="currency == 'INR'")
        def total_is_printed(ctx):
            "Total must be printed on the document"
            return ctx.printed(ctx["total"])
    """

    def wrap(f: Callable[[RuleContext], Any]) -> FunctionRule:
        return FunctionRule(
            f, name=name, field=field, severity=severity, when=when, message=message
        )

    return wrap(fn) if fn is not None else wrap


class NLRule(Rule):
    """A rule written in plain language and checked by the judge model.

    ``NLRule("The premium equals the base premium plus GST", field="premium")``
    All natural-language rules of one evaluation go to the judge in one call.
    """

    kind = "judge"

    def __init__(
        self,
        text: str,
        *,
        name: str | None = None,
        field: str | None = None,
        severity: Severity = "block",
        when: Callable[[RuleContext], bool] | str | None = None,
    ) -> None:
        self.text = text
        self.name = name or _slug(text)
        self.field = field
        self.severity = severity
        self._when = compile_expr(when) if isinstance(when, str) else when

    def applies(self, ctx: RuleContext) -> bool:
        return True if self._when is None else bool(self._when(ctx))

    def question(self) -> dict[str, Any]:
        target = f" (field {self.field!r})" if self.field else ""
        return {
            "type": "boolean",
            "prompt": f"Using the document and the extracted values{target}, is this true? {self.text}",
        }


class ExprRule(Rule):
    """``require`` expression over the extracted values (from YAML or code)."""

    def __init__(
        self,
        name: str,
        require: str,
        *,
        when: str | None = None,
        field: str | None = None,
        severity: Severity = "block",
        message: str | None = None,
    ) -> None:
        self.name = name
        self.require = require
        self._require = compile_expr(require)
        self._when = compile_expr(when) if when else None
        self.field = field
        self.severity = severity
        self.message = message or f"requires {require}"

    def applies(self, ctx: RuleContext) -> bool:
        return True if self._when is None else bool(self._when(ctx))

    def check(self, ctx: RuleContext) -> RuleOutcome:
        try:
            passed = bool(self._require(ctx))
        except Exception as exc:
            return self.outcome(False, f"could not evaluate {self.require!r}: {exc}")
        return self.outcome(passed, "" if passed else self.message)


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")[:48] or "nl_rule"


# ── safe expressions ──────────────────────────────────────────────────────

_BIN = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.Mod: operator.mod,
    ast.FloorDiv: operator.floordiv,
    ast.Pow: operator.pow,
}
_CMP = {
    ast.Eq: operator.eq,
    ast.NotEq: operator.ne,
    ast.Lt: operator.lt,
    ast.LtE: operator.le,
    ast.Gt: operator.gt,
    ast.GtE: operator.ge,
    ast.In: lambda a, b: a in b,
    ast.NotIn: lambda a, b: a not in b,
    ast.Is: operator.is_,
    ast.IsNot: operator.is_not,
}


def _num(value: Any) -> Any:
    return float(value) if isinstance(value, Decimal) else value


def _abs_diff(a: Any, b: Any) -> float:
    return abs(float(a) - float(b))


SAFE_FUNCTIONS: dict[str, Callable[..., Any]] = {
    "abs": abs,
    "len": len,
    "min": min,
    "max": max,
    "round": round,
    "float": float,
    "int": int,
    "str": str,
    "lower": lambda s: str(s).lower(),
    "upper": lambda s: str(s).upper(),
    "present": lambda v: v not in (None, "", [], {}),
    "diff": _abs_diff,
    "matches": lambda s, pattern: s is not None and re.search(pattern, str(s)) is not None,
}


def compile_expr(
    source: str, functions: Mapping[str, Callable[..., Any]] | None = None
) -> Callable[[RuleContext], Any]:
    """Compile a small, side-effect-free expression over field names.

    Supports arithmetic, comparisons, ``and/or/not``, ``in``, literals, lists
    and the functions in :data:`SAFE_FUNCTIONS` (``present(x)``,
    ``diff(a, b)``, ``matches(x, '^[A-Z]')``...).  ``printed(x)`` checks the
    value appears in the document.  Unknown names evaluate to ``None``.
    """
    tree = ast.parse(source, mode="eval")
    funcs = {**SAFE_FUNCTIONS, **(functions or {})}

    def ev(node: ast.AST, ctx: RuleContext) -> Any:
        if isinstance(node, ast.Expression):
            return ev(node.body, ctx)
        if isinstance(node, ast.Constant):
            return node.value
        if isinstance(node, ast.Name):
            if node.id in {"True", "False", "None"}:
                return {"True": True, "False": False, "None": None}[node.id]
            return _num(ctx.values.get(node.id))
        if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
            return [ev(e, ctx) for e in node.elts]
        if isinstance(node, ast.BoolOp):
            if isinstance(node.op, ast.And):
                return all(ev(v, ctx) for v in node.values)
            return any(ev(v, ctx) for v in node.values)
        if isinstance(node, ast.UnaryOp):
            operand = ev(node.operand, ctx)
            if isinstance(node.op, ast.Not):
                return not operand
            if isinstance(node.op, ast.USub):
                return -operand
            if isinstance(node.op, ast.UAdd):
                return +operand
        if isinstance(node, ast.BinOp) and type(node.op) in _BIN:
            return _BIN[type(node.op)](ev(node.left, ctx), ev(node.right, ctx))
        if isinstance(node, ast.Compare):
            left = ev(node.left, ctx)
            for op, comparator in zip(node.ops, node.comparators, strict=False):
                right = ev(comparator, ctx)
                if type(op) not in _CMP:
                    raise ValueError(f"operator {type(op).__name__} not allowed")
                try:
                    if not _CMP[type(op)](left, right):
                        return False
                except TypeError:  # e.g. None > 0
                    return False
                left = right
            return True
        if isinstance(node, ast.IfExp):
            return ev(node.body, ctx) if ev(node.test, ctx) else ev(node.orelse, ctx)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and not node.keywords:
            args = [ev(a, ctx) for a in node.args]
            if node.func.id == "printed":
                return all(ctx.printed(a) for a in args)
            fn = funcs.get(node.func.id)
            if fn is None:
                raise ValueError(f"function {node.func.id!r} not allowed")
            return fn(*args)
        raise ValueError(f"{type(node).__name__} is not allowed in rule expressions")

    _validate_tree(tree, funcs)
    return lambda ctx: ev(tree, ctx)


_ALLOWED_NODES = (
    ast.Expression,
    ast.Constant,
    ast.Name,
    ast.Load,
    ast.List,
    ast.Tuple,
    ast.Set,
    ast.BoolOp,
    ast.And,
    ast.Or,
    ast.UnaryOp,
    ast.Not,
    ast.USub,
    ast.UAdd,
    ast.BinOp,
    ast.Compare,
    ast.IfExp,
    ast.Call,
    *_BIN.keys(),
    *_CMP.keys(),
)


def _validate_tree(tree: ast.AST, funcs: Mapping[str, Any]) -> None:
    for node in ast.walk(tree):
        if not isinstance(node, _ALLOWED_NODES):
            raise ValueError(f"{type(node).__name__} is not allowed in rule expressions")
        if isinstance(node, ast.Call):
            if not isinstance(node.func, ast.Name) or node.keywords:
                raise ValueError("only plain function calls are allowed")
            if node.func.id != "printed" and node.func.id not in funcs:
                raise ValueError(f"function {node.func.id!r} not allowed")


# ── YAML ──────────────────────────────────────────────────────────────────


def rules_from_config(items: Iterable[Mapping[str, Any]]) -> list[Rule]:
    """Build rules from dicts (the YAML format).

    .. code-block:: yaml

        - name: idv_for_motor
          when: insurance_type == 'Motor'
          require: idv > 0
          field: idv
          severity: block          # reject | block | warn
          message: Motor policies must print an IDV
        - name: premium_math
          judge: The total premium equals the base premium plus GST.
          field: total_premium
    """
    built: list[Rule] = []
    for item in items:
        name = str(item.get("name") or "")
        severity = item.get("severity", "block")
        if severity not in ("reject", "block", "warn"):
            raise ValueError(f"rule {name!r}: severity must be reject, block or warn")
        if "judge" in item:
            built.append(
                NLRule(
                    str(item["judge"]),
                    name=name or None,
                    field=item.get("field"),
                    severity=severity,
                    when=item.get("when"),
                )
            )
        elif "require" in item:
            if not name:
                raise ValueError("expression rules need a name")
            built.append(
                ExprRule(
                    name,
                    str(item["require"]),
                    when=item.get("when"),
                    field=item.get("field"),
                    severity=severity,
                    message=item.get("message"),
                )
            )
        else:
            raise ValueError(f"rule {name!r} needs 'require' or 'judge'")
    return built


def load_rules(source: str | Path) -> list[Rule]:
    """Load rules from a YAML file path or YAML text (needs ``pip install sora-agent[yaml]``)."""
    try:
        import yaml
    except ImportError as exc:  # pragma: no cover
        raise ImportError("YAML rules need PyYAML: pip install 'sora-agent[yaml]'") from exc
    text = (
        Path(source).read_text(encoding="utf-8")
        if isinstance(source, Path)
        or (isinstance(source, str) and "\n" not in source and Path(source).exists())
        else str(source)
    )
    data = yaml.safe_load(text) or []
    if isinstance(data, dict):
        data = data.get("rules", [])
    return rules_from_config(data)
