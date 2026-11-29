"""Extract a tax invoice and auto-approve it when every critical value is printed.

python examples/invoice.py path/to/invoice.pdf
"""

import sys
from datetime import date
from decimal import Decimal

from pydantic import BaseModel

import sora_agent
from sora_agent import field, rule


class Invoice(BaseModel):
    """the tax invoice"""

    number: str = field("Invoice number", verbatim=True, critical=True)
    issued: date | None = field("Invoice date")
    seller: str | None = field("Seller / supplier name", verbatim=True)
    subtotal: Decimal | None = field("Taxable amount before tax")
    tax: Decimal | None = field("Total tax (GST/VAT)")
    total: Decimal | None = field(
        "Grand total payable", critical=True, hint=r"grand total|amount payable"
    )
    currency: str | None = field("Currency", choices=["INR", "USD", "EUR", "GBP"])


@rule(field="total", when="present(subtotal) and present(tax)")
def total_adds_up(ctx):
    "Grand total must equal subtotal plus tax"
    return abs(ctx["subtotal"] + ctx["tax"] - ctx["total"]) < Decimal("0.01")


if __name__ == "__main__":
    result = sora_agent.extract(sys.argv[1], Invoice, rules=[total_adds_up], gate=sora_agent.Gate())
    print(result.data)
    print(result.verdict.decision, result.verdict.blockers)
