"""Pick the policy schedule out of several attachments, extract it, verify it with YAML rules.

python examples/insurance_policy.py proposal.pdf schedule.pdf receipt.pdf
"""

import sys
from datetime import date
from decimal import Decimal
from pathlib import Path

from pydantic import BaseModel

import nirmala
from nirmala import field

HONORIFICS = ["MR.", "MRS.", "MS.", "DR.", "SMT.", "SHRI."]


class Policy(BaseModel):
    """the insurance policy schedule (not a proposal form, receipt or brochure)"""

    policy_number: str = field("Policy number", verbatim=True, critical=True)
    insurer: str | None = field("Insurance company name", verbatim=True)
    insured_name: str | None = field(
        "Name of the insured", verbatim=True, prefixes=HONORIFICS, critical=True
    )
    insurance_type: str | None = field(
        "Line of business", choices=["Motor", "Health", "Life", "Travel", "Home"]
    )
    start_date: date | None = field("Policy start date", critical=True)
    end_date: date | None = field("Policy end date")
    sum_insured: Decimal | None = field("Sum insured / cover amount")
    idv: Decimal | None = field("Insured Declared Value (motor only)", hint=r"\bIDV\b")
    net_premium: Decimal | None = field("Premium before tax")
    gst: Decimal | None = field("GST on premium")
    total_premium: Decimal | None = field(
        "Total premium payable", critical=True, hint=r"total premium"
    )


if __name__ == "__main__":
    rules = nirmala.load_rules(Path(__file__).parent / "rules" / "insurance.yaml")
    pipe = nirmala.Pipeline(rules=rules, gate=nirmala.Gate(field=80, average=90))
    result = pipe.run_best(sys.argv[1:], Policy)
    print(result.document.name, result.data)
    print(result.verdict.decision, result.verdict.blockers)
