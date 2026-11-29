from datetime import date
from decimal import Decimal

import pytest
from pydantic import BaseModel

import sora_agent
from sora_agent import Document, ExtractionError, Extractor, Normalizers, field
from sora_agent.extract import parse_json_object
from sora_agent.testing import FakeLLM


class Invoice(BaseModel):
    """the tax invoice"""

    number: str = field("Invoice number", verbatim=True, critical=True)
    issued: date | None = field("Invoice date")
    customer: str | None = field("Billed customer", verbatim=True, prefixes=["MR.", "MRS."])
    total: Decimal | None = field("Grand total", hint=r"grand total")
    currency: str | None = field("Currency", choices=["INR", "USD"])


REPLY = {
    "number": "inv-2026-0042",
    "issued": "14/03/2026",
    "customer": "Kapil Mittal",
    "total": "Rs. 1,18,000.00",
    "currency": "inr",
}


def test_extract_grounds_and_normalizes(invoice_pdf):
    llm = FakeLLM([REPLY])
    result = Extractor(llm).extract(invoice_pdf, Invoice)
    assert result.ok and result.mode == "text" and result.pages == [1]
    assert result.data.number == "INV-2026-0042"
    assert result.data.customer == "MR. KAPIL MITTAL"
    assert result.data.issued == date(2026, 3, 14)
    assert result.data.total == Decimal("118000.00")
    assert result.data.currency == "INR"
    prompt = llm.calls[0]["prompt"]
    assert '"number"' in prompt and "INV-2026-0042" in prompt and "One of" in prompt


def test_notes_for_unverified_and_bad_choice(invoice_pdf):
    reply = dict(REPLY, customer="Someone Else", currency="GBP")
    result = Extractor(FakeLLM([reply])).extract(invoice_pdf, Invoice)
    assert result.data.customer == "Someone Else"
    assert result.data.currency is None
    assert "verbatim" in result.notes["customer"] and "allowed" in result.notes["currency"]


def test_custom_normalizers_and_postprocessor(invoice_pdf):
    def add_tax(record, text):
        record["customer"] = (record["customer"] or "").title()
        return record

    ex = Extractor(
        FakeLLM([REPLY]),
        normalizers=Normalizers(by_field={"number": lambda v, ctx: v.replace("-", "")}),
        postprocessors=[add_tax],
    )
    result = ex.extract(invoice_pdf, Invoice)
    assert result.data.number == "INV20260042"
    assert result.data.customer == "Mr. Kapil Mittal"


def test_invalid_optional_value_is_dropped(invoice_pdf):
    class Strict(BaseModel):
        number: str = field("n")
        count: int | None = field("c", normalize=lambda v: v)

    result = Extractor(FakeLLM([{"number": "X", "count": "many"}])).extract(invoice_pdf, Strict)
    assert result.data.count is None
    assert result.validation_errors and "dropped" in result.notes["count"]


def test_invalid_required_value_fails_validation(invoice_pdf):
    class Strict(BaseModel):
        count: int = field("c", normalize=lambda v: v)

    result = Extractor(FakeLLM([{"count": "many"}])).extract(invoice_pdf, Strict)
    assert not result.ok and result.validation_errors


def test_empty_reply_raises(invoice_pdf):
    with pytest.raises(ExtractionError):
        Extractor(FakeLLM([{"number": None}])).extract(invoice_pdf, Invoice)
    with pytest.raises(ExtractionError):
        Extractor(FakeLLM(["not json"])).extract(invoice_pdf, Invoice)


def test_vision_fallback_for_scans(scanned):
    llm = FakeLLM([{"number": "INV-4471"}])
    result = Extractor(llm).extract(scanned, Invoice)
    assert result.mode == "vision" and result.data.number == "INV-4471"
    assert len(llm.calls[0]["images"]) == 1


def test_vision_disabled(scanned):
    with pytest.raises(ExtractionError):
        Extractor(FakeLLM([]), vision=False).extract(scanned, Invoice)


def test_vision_client_override(scanned):
    text_llm, vision_llm = FakeLLM([]), FakeLLM([{"number": "X"}])
    Extractor(text_llm, vision_llm=vision_llm, vision_model="p/vision").extract(scanned, Invoice)
    assert vision_llm.calls[0]["model"] == "p/vision" and not text_llm.calls


def test_encrypted_with_passwords(encrypted_invoice):
    result = Extractor(FakeLLM([REPLY]), passwords=["s3cret"]).extract(encrypted_invoice, Invoice)
    assert result.data.number == "INV-2026-0042"


def test_extract_best_selects_document(invoice_pdf, long_pdf):
    llm = FakeLLM(["invoice.pdf", REPLY])
    docs = [
        Document(long_pdf, "terms.pdf"),
        Document(invoice_pdf, "invoice.pdf"),
        Document(invoice_pdf, "copy.pdf"),
    ]
    result = Extractor(llm).extract_best(docs, Invoice)
    assert result.document.name == "invoice.pdf"
    assert "the tax invoice" in llm.calls[0]["prompt"] and "copy.pdf" not in llm.calls[0]["prompt"]


def test_extract_best_uncertain(invoice_pdf, long_pdf):
    with pytest.raises(ExtractionError):
        Extractor(FakeLLM(["UNCERTAIN"])).extract_best(
            [invoice_pdf, Document(long_pdf, "b.pdf")], Invoice
        )


def test_events_are_emitted(invoice_pdf):
    seen = []
    Extractor(FakeLLM([REPLY]), events=lambda e, d: seen.append(e)).extract(invoice_pdf, Invoice)
    assert seen == ["extract.started", "extract.text", "extract.finished"]


async def test_aextract(invoice_pdf):
    result = await sora_agent.aextract(invoice_pdf, Invoice, llm=FakeLLM([REPLY]))
    assert result.data.number == "INV-2026-0042"


def test_parse_json_object_variants():
    assert parse_json_object('```json\n{"a": 1}\n```') == {"a": 1}
    assert parse_json_object('Sure! {"a": 2} done') == {"a": 2}
    with pytest.raises(ExtractionError):
        parse_json_object("[1, 2]")


def test_to_dict(invoice_pdf):
    out = Extractor(FakeLLM([REPLY])).extract(invoice_pdf, Invoice).to_dict()
    assert out["data"]["number"] == "INV-2026-0042" and out["verdict"] is None


def test_nested_models_and_default_factory(invoice_pdf):
    class Line(BaseModel):
        item: str
        amount: Decimal

    class WithLines(BaseModel):
        number: str = field("n")
        lines: list[Line] = field("rows", default_factory=list)

    llm = FakeLLM([{"number": "INV-2026-0042", "lines": [{"item": "Pens", "amount": "10.5"}]}])
    result = Extractor(llm).extract(invoice_pdf, WithLines)
    assert result.data.lines[0].amount == Decimal("10.5")
    assert "Nested object schemas" in llm.calls[0]["prompt"]
    assert WithLines(number="x").lines == []


def test_examples_import():
    import importlib.util
    import pathlib

    for path in pathlib.Path("examples").glob("*.py"):
        spec = importlib.util.spec_from_file_location(path.stem, path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
