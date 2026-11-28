"""Grounding: keep extracted values faithful to what the document actually prints.

* :func:`verbatim_match` snaps an LLM-normalized string back to the exact
  printed span (case, spacing and punctuation preserved).
* :func:`parse_number`, :func:`parse_date` and :func:`snap_choice` are the
  default normalizers.  Replace any of them per field or per type through
  :class:`Normalizers`.
"""

from __future__ import annotations

import difflib
import re
import types
from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Union, get_args, get_origin

from .providers import NormalizeContext, Normalizer

_CURRENCY_CODES = "usd|eur|gbp|inr|aud|cad|sgd|chf|jpy|cny|hkd|aed|sar|thb|myr|nzd|krw|twd|sek|nok|dkk|zar|kwd|bhd|qar|omr|jod"
_CURRENCY_RE = re.compile(rf"(?:[₹$€£¥]|\brs\.?|\b(?:{_CURRENCY_CODES})\b)", re.IGNORECASE)


# ── verbatim ──────────────────────────────────────────────────────────────


def verbatim_match(value: str, text: str) -> str | None:
    """Return the exact span of *text* that matches *value*.

    Matching ignores case, whitespace and punctuation but requires word
    boundaries, so ``"SON"`` never matches inside ``"PERSON"``.
    """
    collapsed = re.sub(r"\s+", " ", text or "")
    fp_chars: list[str] = []
    pos_map: list[int] = []
    for i, ch in enumerate(collapsed):
        if ch.isalnum():
            fp_chars.append(ch.lower())
            pos_map.append(i)
    value_fp = "".join(ch.lower() for ch in str(value) if ch.isalnum())
    if not pos_map or not value_fp:
        return None
    fingerprint = "".join(fp_chars)
    start = fingerprint.find(value_fp)
    while start != -1:
        span_start = pos_map[start]
        span_end = pos_map[start + len(value_fp) - 1]
        before_ok = span_start == 0 or not collapsed[span_start - 1].isalnum()
        after_ok = span_end + 1 >= len(collapsed) or not collapsed[span_end + 1].isalnum()
        if before_ok and after_ok:
            return collapsed[span_start : span_end + 1]
        start = fingerprint.find(value_fp, start + 1)
    return None


def verbatim_with_prefixes(value: str, text: str, prefixes: Sequence[str] = ()) -> str | None:
    """Like :func:`verbatim_match`, but prefer a printed form that starts with one of *prefixes*.

    Useful for honorifics: with ``prefixes=("MR.", "DR.")`` a model answer of
    ``"Kapil Mittal"`` becomes the printed ``"MR. KAPIL MITTAL"``.
    """
    for prefix in sorted(prefixes, key=len, reverse=True):
        found = verbatim_match(f"{prefix} {value}", text)
        if found:
            return found
    return verbatim_match(value, text)


# ── numbers ───────────────────────────────────────────────────────────────


def parse_number(value: Any) -> Decimal | None:
    """Parse a printed amount: ``"₹ 1,23,456.00"`` -> ``Decimal("123456.00")``.

    Strips currency symbols/codes, grouping commas and spaces, the Indian
    ``/-`` suffix, and reads ``(1,200)`` as negative.  Returns ``None`` when
    nothing numeric remains.
    """
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float, Decimal)):
        return Decimal(str(value))
    s = _CURRENCY_RE.sub("", str(value)).strip()
    negative = s.startswith("(") and s.endswith(")")
    s = s.strip("()").replace(",", "").replace(" ", "").rstrip("/-").strip()
    if s.startswith("-"):
        negative, s = True, s[1:]
    if not re.fullmatch(r"\d+(?:\.\d+)?", s):
        return None
    try:
        number = Decimal(s)
    except InvalidOperation:
        return None
    return -number if negative else number


# ── dates ─────────────────────────────────────────────────────────────────

_MONTHS = {
    m: i
    for i, m in enumerate(
        ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"],
        start=1,
    )
}


def parse_date(value: Any, *, dayfirst: bool = True) -> date | None:
    """Parse common printed dates; ``None`` when unrecognised.

    Handles ISO (``2026-05-01``, with or without time), ``01/05/2026``,
    ``01-05-26`` (*dayfirst* decides day/month order), ``1 May 2026``,
    ``May 1, 2026`` and ``01-May-2026``.
    """
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    s = str(value).strip()
    if m := re.match(r"^(\d{4})-(\d{1,2})-(\d{1,2})", s):
        return _safe_date(int(m[1]), int(m[2]), int(m[3]))
    if m := re.match(r"^(\d{1,2})[./-](\d{1,2})[./-](\d{2,4})\b", s):
        a, b, y = int(m[1]), int(m[2]), _year(m[3])
        day, month = (a, b) if dayfirst else (b, a)
        return _safe_date(y, month, day) or _safe_date(y, day, month)
    if m := re.match(r"^(\d{1,2})(?:st|nd|rd|th)?[\s./-]*([A-Za-z]{3,9})[\s.,/-]*(\d{2,4})\b", s):
        named = _MONTHS.get(m[2][:3].lower())
        return _safe_date(_year(m[3]), named, int(m[1])) if named else None
    if m := re.match(r"^([A-Za-z]{3,9})[\s.]+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})\b", s):
        named = _MONTHS.get(m[1][:3].lower())
        return _safe_date(int(m[3]), named, int(m[2])) if named else None
    return None


def _year(text: str) -> int:
    y = int(text)
    return y + 2000 if y < 100 else y


def _safe_date(year: int, month: int | None, day: int) -> date | None:
    try:
        return date(year, month or 0, day)
    except ValueError:
        return None


def date_spellings(value: date) -> list[str]:
    """Ways a document may print *value* (for evidence checks)."""
    d, m, y = value.day, value.month, value.year
    mon = value.strftime("%b")
    month = value.strftime("%B")
    return [
        f"{d:02d}/{m:02d}/{y}",
        f"{d}/{m}/{y}",
        f"{d:02d}-{m:02d}-{y}",
        f"{d}-{m}-{y}",
        f"{d:02d}.{m:02d}.{y}",
        value.isoformat(),
        f"{d:02d}-{mon}-{y}",
        f"{d} {mon} {y}",
        f"{d:02d} {mon} {y}",
        f"{d} {month} {y}",
        f"{d:02d} {month} {y}",
        f"{month} {d}, {y}",
        f"{d:02d}/{m:02d}/{y % 100:02d}",
    ]


# ── choices ───────────────────────────────────────────────────────────────


def snap_choice(value: Any, choices: Iterable[str], *, cutoff: float = 0.85) -> str | None:
    """Map *value* onto one of *choices* (case-insensitive, then fuzzy); else ``None``."""
    if value is None:
        return None
    options = list(choices)
    raw = str(value).strip()
    for option in options:
        if option.lower() == raw.lower():
            return option
    keys = {re.sub(r"[^a-z0-9]", "", o.lower()): o for o in options}
    squashed = re.sub(r"[^a-z0-9]", "", raw.lower())
    if squashed in keys:
        return keys[squashed]
    close = difflib.get_close_matches(raw.lower(), [o.lower() for o in options], n=1, cutoff=cutoff)
    if close:
        return next(o for o in options if o.lower() == close[0])
    return None


# ── registry ──────────────────────────────────────────────────────────────


def _unwrap_optional(annotation: Any) -> Any:
    if get_origin(annotation) in (Union, types.UnionType):
        args = [a for a in get_args(annotation) if a is not type(None)]
        if len(args) == 1:
            return args[0]
    return annotation


def _number_normalizer(kind: type) -> Normalizer:
    def normalize(value: Any, ctx: NormalizeContext) -> Any:
        number = parse_number(value)
        if number is None:
            return None
        if kind is int:
            return int(number)
        if kind is float:
            return float(number)
        return number

    return normalize


def _date_normalizer(value: Any, ctx: NormalizeContext) -> Any:
    return parse_date(value)


class Normalizers:
    """Which normalizer runs for each field.

    Resolution order for a field: ``by_field[name]`` -> the field's own
    ``nirmala_field(normalize=...)`` -> ``by_type[annotation]`` -> unchanged.
    Pass ``None`` as a value to switch a default off.

    >>> norms = Normalizers(by_field={"policy_no": str.upper}, by_type={date: my_date_parser})
    """

    def __init__(
        self,
        by_field: Mapping[str, Callable[..., Any] | None] | None = None,
        by_type: Mapping[Any, Callable[..., Any] | None] | None = None,
    ) -> None:
        self.by_type: dict[Any, Callable[..., Any] | None] = {
            Decimal: _number_normalizer(Decimal),
            float: _number_normalizer(float),
            int: _number_normalizer(int),
            date: _date_normalizer,
        }
        self.by_type.update(by_type or {})
        self.by_field: dict[str, Callable[..., Any] | None] = dict(by_field or {})

    def resolve(
        self, name: str, annotation: Any, own: Callable[..., Any] | None
    ) -> Callable[..., Any] | None:
        if name in self.by_field:
            return self.by_field[name]
        if own is not None:
            return own
        return self.by_type.get(_unwrap_optional(annotation))


def call_normalizer(fn: Callable[..., Any], value: Any, ctx: NormalizeContext) -> Any:
    """Call *fn* as ``fn(value, ctx)`` or, for one-argument callables like ``str.upper``, ``fn(value)``."""
    return fn(value, ctx) if _accepts_two(fn) else fn(value)


def _accepts_two(fn: Callable[..., Any]) -> bool:
    import inspect

    try:
        params = list(inspect.signature(fn).parameters.values())
    except (TypeError, ValueError):  # builtins without signatures
        return False
    if any(p.kind is p.VAR_POSITIONAL for p in params):
        return True
    positional = [p for p in params if p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD)]
    return len(positional) >= 2
