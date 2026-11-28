"""Synthetic fixtures: every PDF is generated at test time. No real documents."""

from __future__ import annotations

import io
from pathlib import Path

import pytest
from fpdf import FPDF
from PIL import Image as PILImage
from PIL import ImageDraw


def text_pdf(pages: list[str]) -> bytes:
    pdf = FPDF()
    pdf.set_font("Helvetica", size=11)
    for body in pages:
        pdf.add_page()
        for line in body.splitlines():
            pdf.cell(0, 7, line, new_x="LMARGIN", new_y="NEXT")
    return bytes(pdf.output())


def scanned_pdf(text: str) -> bytes:
    img = PILImage.new("RGB", (900, 300), "white")
    ImageDraw.Draw(img).text((40, 120), text, fill="black")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    buf.seek(0)
    pdf = FPDF()
    pdf.add_page()
    pdf.image(buf, x=10, y=10, w=180)
    return bytes(pdf.output())


def encrypt(content: bytes, password: str) -> bytes:
    from pypdf import PdfReader, PdfWriter

    writer = PdfWriter(clone_from=PdfReader(io.BytesIO(content)))
    writer.encrypt(user_password=password, owner_password=password + "-owner", algorithm="AES-128")
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


INVOICE_TEXT = """ACME SUPPLIES PVT LTD
Tax Invoice
Invoice No: INV-2026-0042
Invoice Date: 14/03/2026
Bill To: MR. KAPIL MITTAL
Subtotal: Rs. 1,00,000.00
GST @ 18%: Rs. 18,000.00
Grand Total: Rs. 1,18,000.00"""


@pytest.fixture
def invoice_pdf() -> bytes:
    return text_pdf([INVOICE_TEXT])


@pytest.fixture
def long_pdf() -> bytes:
    pages = [f"Terms and conditions page {i}" for i in range(1, 9)]
    pages.append("Premium Schedule\nTotal Premium 5,041.00")
    return text_pdf(pages)


@pytest.fixture
def scanned() -> bytes:
    return scanned_pdf("INV-4471  TOTAL 990.00")


@pytest.fixture
def encrypted_invoice(invoice_pdf: bytes) -> bytes:
    return encrypt(invoice_pdf, "s3cret")


@pytest.fixture
def tmp_invoice(tmp_path: Path, invoice_pdf: bytes) -> Path:
    path = tmp_path / "invoice.pdf"
    path.write_bytes(invoice_pdf)
    return path
