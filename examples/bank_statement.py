"""Nested models: a bank statement with its transactions.

python examples/bank_statement.py statement.pdf
"""

import sys
from datetime import date
from decimal import Decimal

from pydantic import BaseModel

import sora_agent
from sora_agent import field


class Transaction(BaseModel):
    on: date
    description: str
    amount: Decimal  # negative for debits


class Statement(BaseModel):
    """the bank account statement"""

    account_number: str = field("Account number", verbatim=True, critical=True)
    holder: str | None = field("Account holder name", verbatim=True)
    opening_balance: Decimal | None = field("Opening balance")
    closing_balance: Decimal | None = field("Closing balance", critical=True)
    transactions: list[Transaction] = field(
        "Every transaction row, debits negative", default_factory=list
    )


@sora_agent.rule(field="closing_balance")
def balances_reconcile(ctx):
    "Opening balance plus transactions must equal the closing balance"
    if ctx["opening_balance"] is None:
        return None  # not applicable
    moved = sum(Decimal(str(t["amount"])) for t in ctx.get("transactions", []))
    return abs(ctx["opening_balance"] + moved - ctx["closing_balance"]) < Decimal("0.01")


if __name__ == "__main__":
    ex = sora_agent.Extractor(max_pages=10, max_chars=60000)
    result = sora_agent.Pipeline(ex, rules=[balances_reconcile]).run(sys.argv[1], Statement)
    print(len(result.data.transactions), "transactions;", result.verdict.decision)
