import pytest

from sora_agent import Document, PasswordRequired, dedupe, select_pages
from sora_agent.documents import Page, join_pages
from sora_agent.errors import DocumentError


def test_open_path_and_read_pages(tmp_invoice):
    doc = Document.open(tmp_invoice)
    assert doc.name == "invoice.pdf"
    pages = doc.pages()
    assert len(pages) == 1
    assert "INV-2026-0042" in pages[0].text


def test_open_bytes_and_file(invoice_pdf, tmp_invoice):
    assert Document.open(invoice_pdf, name="a.pdf").name == "a.pdf"
    with open(tmp_invoice, "rb") as fh:
        assert Document.open(fh).name == "invoice.pdf"
    with pytest.raises(TypeError):
        Document.open(123)


def test_broken_reason():
    assert Document(b"").broken_reason() == "empty file"
    assert "not a PDF" in Document(b"hello").broken_reason()


def test_dedupe(invoice_pdf, long_pdf):
    docs = dedupe([Document(invoice_pdf, "a"), Document(invoice_pdf, "b"), Document(long_pdf, "c")])
    assert [d.name for d in docs] == ["a", "c"]


def test_select_pages_pulls_hinted_later_page(long_pdf):
    pages = Document(long_pdf).pages()
    picked = select_pages(pages, max_pages=6, hints=[r"total premium\s+[\d,]+"])
    assert [p.number for p in picked] == [1, 2, 3, 4, 5, 6, 9]
    assert [p.number for p in select_pages(pages, max_pages=6)] == [1, 2, 3, 4, 5, 6]


def test_join_pages_truncates():
    text = join_pages([Page(1, "x" * 50)], max_chars=20)
    assert text.endswith("[TRUNCATED]")


@pytest.mark.parametrize("source", [["nope", "s3cret"], lambda doc: ["s3cret"]])
def test_unlock_with_candidates(encrypted_invoice, source):
    doc = Document(encrypted_invoice, "locked.pdf")
    assert doc.is_encrypted()
    doc.unlock(source)
    assert doc.password == "s3cret"
    assert "INV-2026-0042" in doc.pages()[0].text


def test_unlock_with_provider_object(encrypted_invoice):
    class Store:
        def passwords_for(self, document):
            assert document.metadata["lead"] == "L1"
            return ["s3cret"]

    doc = Document(encrypted_invoice, "locked.pdf", {"lead": "L1"}).unlock(Store())
    assert doc.password == "s3cret"


def test_unlock_failure(encrypted_invoice):
    with pytest.raises(PasswordRequired) as info:
        Document(encrypted_invoice, "locked.pdf").unlock(["bad"])
    assert info.value.tried == 1


def test_unencrypted_unlock_is_noop(invoice_pdf):
    doc = Document(invoice_pdf)
    assert not doc.is_encrypted()
    assert doc.unlock(["x"]) is doc and doc.password is None


def test_scanned_has_no_text_but_renders(scanned):
    doc = Document(scanned)
    assert doc.pages(max_text_pages=6) == []
    images = doc.render_jpeg(2, max_dim=400)
    assert len(images) == 1 and len(images[0]) > 100


def test_render_bad_pdf():
    with pytest.raises(DocumentError):
        Document(b"%PDF-1.4 broken").render_jpeg()
