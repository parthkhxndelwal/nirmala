"""How an application plugs its own logic into sora_agent.

Passwords from your database, your own date/number rules, a domain post-processor,
progress events into your logger, and a different model gateway.
"""

import logging
from datetime import date, timedelta

from pydantic import BaseModel

import sora_agent
from sora_agent import NormalizeContext, Normalizers, OpenAICompatibleClient, field

log = logging.getLogger("myapp")


class PasswordStore:
    """Anything with passwords_for(document) works; so does a plain function or list."""

    def __init__(self, db):
        self.db = db

    def passwords_for(self, document):
        customer = self.db.get(document.metadata.get("customer_id"), {})
        dob = customer.get("dob")  # e.g. insurers often use DDMMYYYY of birth
        return [p for p in (customer.get("password"), dob and dob.strftime("%d%m%Y")) if p]


def policy_number(value, ctx: NormalizeContext):
    return str(value).replace(" ", "").upper()


def us_dates(value, ctx):
    return sora_agent.parse_date(value, dayfirst=False)


def derive_end_date(record, document_text):
    if record.get("start_date") and not record.get("end_date"):
        record["end_date"] = record["start_date"] + timedelta(days=364)
    return record


class Policy(BaseModel):
    policy_number: str = field("Policy number", critical=True)
    start_date: date | None = field("Start date")
    end_date: date | None = field("End date")


extractor = sora_agent.Extractor(
    llm=OpenAICompatibleClient("openai/gpt-5.6-luna", base_url="https://openrouter.ai/api"),
    passwords=PasswordStore(db={}),
    normalizers=Normalizers(by_field={"policy_number": policy_number}, by_type={date: us_dates}),
    postprocessors=[derive_end_date],
    events=lambda event, data: log.info("%s %s", event, data),
)
