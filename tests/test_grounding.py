from datetime import date
from decimal import Decimal

import pytest

from sora_agent import Normalizers, parse_date, parse_number, snap_choice, verbatim_match
from sora_agent.grounding import call_normalizer, date_spellings, verbatim_with_prefixes
from sora_agent.providers import NormalizeContext

TEXT = "Bill To: MR. KAPIL MITTAL\nNominee: Son   of insured\nPERSON listed"


def test_verbatim_preserves_printed_form():
    assert verbatim_match("kapil mittal", TEXT) == "KAPIL MITTAL"
    assert verbatim_match("son of", TEXT) == "Son of"
    assert verbatim_match("SON", "PERSON") is None
    assert verbatim_match("", TEXT) is None


def test_verbatim_prefixes():
    assert verbatim_with_prefixes("Kapil Mittal", TEXT, ("MR.", "M.")) == "MR. KAPIL MITTAL"
    assert verbatim_with_prefixes("Kapil Mittal", TEXT) == "KAPIL MITTAL"


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("₹ 1,23,456.00", Decimal("123456.00")),
        ("Rs. 1,00,000/-", Decimal("100000")),
        ("USD 500", Decimal("500")),
        ("(1,200.50)", Decimal("-1200.50")),
        (-3, Decimal("-3")),
        (12.5, Decimal("12.5")),
        ("n/a", None),
        (None, None),
        (True, None),
    ],
)
def test_parse_number(raw, expected):
    assert parse_number(raw) == expected


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("2026-05-01", date(2026, 5, 1)),
        ("2026-05-01T10:00:00", date(2026, 5, 1)),
        ("01/05/2026", date(2026, 5, 1)),
        ("1-5-26", date(2026, 5, 1)),
        ("13/01/2026", date(2026, 1, 13)),
        ("1 May 2026", date(2026, 5, 1)),
        ("01-May-2026", date(2026, 5, 1)),
        ("May 1, 2026", date(2026, 5, 1)),
        ("31st December 2025", date(2025, 12, 31)),
        ("soon", None),
    ],
)
def test_parse_date(raw, expected):
    assert parse_date(raw) == expected


def test_parse_date_monthfirst():
    assert parse_date("05/01/2026", dayfirst=False) == date(2026, 5, 1)


def test_date_spellings_cover_common_forms():
    spellings = date_spellings(date(2026, 3, 14))
    assert "14/03/2026" in spellings and "14-Mar-2026" in spellings


def test_snap_choice():
    options = ["Motor", "Health", "Life Insurance"]
    assert snap_choice("motor", options) == "Motor"
    assert snap_choice("life-insurance", options) == "Life Insurance"
    assert snap_choice("Helth", options) == "Health"
    assert snap_choice("Marine", options) is None


def test_normalizers_resolution_order():
    own = lambda v: "own"  # noqa: E731
    norms = Normalizers(by_field={"a": lambda v: "field"}, by_type={str: lambda v: "type"})
    assert norms.resolve("a", str, own)("x") == "field"
    assert norms.resolve("b", str, own)("x") == "own"
    assert norms.resolve("c", str, None)("x") == "type"
    assert norms.resolve("d", Decimal | None, None) is not None
    assert Normalizers(by_type={date: None}).resolve("e", date, None) is None


def test_call_normalizer_supports_one_and_two_args():
    ctx = NormalizeContext("f", "doc", {}, str)
    assert call_normalizer(str.upper, "ab", ctx) == "AB"
    assert call_normalizer(lambda v, c: f"{v}:{c.field}", "ab", ctx) == "ab:f"
