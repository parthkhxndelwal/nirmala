"""sora: grounded, verifiable document extraction.

PDFs in; typed Pydantic models and an auditable verdict out.

.. code-block:: python

    import sora_agent
    from pydantic import BaseModel

    class Invoice(BaseModel):
        number: str = sora_agent.field("Invoice number", verbatim=True, critical=True)
        total: float | None = sora_agent.field("Grand total")

    result = sora_agent.extract("invoice.pdf", Invoice, gate=sora_agent.Gate())
    print(result.data, result.verdict.decision)
"""

from ._version import __version__
from .decisions import (
    DecisionEngine,
    Gate,
    Judge,
    NLRule,
    Rule,
    RuleContext,
    RuleOutcome,
    Verdict,
    load_rules,
    rule,
    rules_from_config,
)
from .documents import Document, Page, dedupe, select_pages
from .errors import DocumentError, ExtractionError, LLMError, PasswordRequired, SoraError
from .extract import ExtractionResult, Extractor
from .grounding import Normalizers, parse_date, parse_number, snap_choice, verbatim_match
from .llm import Image, LLMClient, OpenAICompatibleClient, OpenCodeClient
from .pipeline import Pipeline, aextract, extract
from .providers import EventSink, NormalizeContext, PasswordProvider
from .schema import field

__all__ = [
    "DecisionEngine",
    "Document",
    "DocumentError",
    "EventSink",
    "ExtractionError",
    "ExtractionResult",
    "Extractor",
    "Gate",
    "Image",
    "Judge",
    "LLMClient",
    "LLMError",
    "NLRule",
    "SoraError",
    "NormalizeContext",
    "Normalizers",
    "OpenAICompatibleClient",
    "OpenCodeClient",
    "Page",
    "PasswordProvider",
    "PasswordRequired",
    "Pipeline",
    "Rule",
    "RuleContext",
    "RuleOutcome",
    "Verdict",
    "__version__",
    "aextract",
    "dedupe",
    "extract",
    "field",
    "load_rules",
    "parse_date",
    "parse_number",
    "rule",
    "rules_from_config",
    "select_pages",
    "snap_choice",
    "verbatim_match",
]
