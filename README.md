# Sora

[![PyPI](https://img.shields.io/pypi/v/sora-agent.svg)](https://pypi.org/project/sora-agent/)
![Python](https://img.shields.io/pypi/pyversions/sora-agent)
[![CI](https://github.com/parthkhxndelwal/sora-agent/actions/workflows/ci.yml/badge.svg)](https://github.com/parthkhxndelwal/sora-agent/actions/workflows/ci.yml)
[![License](https://img.shields.io/badge/license-Apache--2.0-blue.svg)](LICENSE)

Sora is a **data-focused agent for your CRM**. Its core is a lightweight Python engine for **grounded, verifiable document extraction**. You give it
a PDF and a Pydantic model; it gives you back a typed, validated object **and a verdict** on whether
you can trust it: `approve`, `review` or `reject`, with per-field confidence and the reasons behind
every decision.

> **Roadmap:** connecting any CRM as an MCP server, skills that package domain logic, and an
> orchestrator agent that builds record pipelines with business owners in plain language.
> Today the extraction → grounding → rules → verdict engine ships; the agent layer is next.

> Formerly published as `nirmala`. Install `sora-agent` and `import sora_agent`.

It grew out of a production pipeline that reads thousands of insurance policy documents and writes
them into a CRM without a human in the loop. That job taught two lessons that sora is built around:

1. **An LLM's answer is a claim, not a fact.** Every value is snapped back to what the document
   actually prints, normalized, and checked by rules before it is allowed through.
2. **Failure must be loud and fail closed.** If the model is down, unsure or contradicted, the
   record goes to review. No error path can ever produce an approval.

> [!IMPORTANT]
> sora sends document text (or page images, for scans) to the model backend you choose. By
> default that is your local [OpenCode](https://opencode.ai) server, which forwards to whichever
> provider you signed in to. Keep that in mind for sensitive documents.

## Why sora?

| You need | sora gives you |
|---|---|
| Typed output | Any Pydantic model is the schema. Field descriptions become the prompt. |
| Values you can trust | Verbatim snapping, choice snapping, number and date normalization. |
| Your own business logic | Validation rules as Python decorators, plain-English checks, or YAML. |
| A decision, not just data | Per-field confidence plus gates yield `approve` / `review` / `reject`. |
| Real-world PDFs | Scans (vision fallback), encrypted files, duplicates, "which of these 5 files is the policy?" |
| No vendor lock-in | OpenCode (any provider you have signed in to) or any OpenAI-compatible endpoint. |
| Your infrastructure | Passwords, events, normalizers and post-processors are plug-in hooks. |

## Installation

```bash
pip install sora-agent            # core
pip install 'sora-agent[yaml]'    # + YAML rule files
```

sora talks to models through [OpenCode](https://opencode.ai) by default. Install it and sign in
once (`opencode auth login`); sora starts and stops a private `opencode serve` for you. Prefer a
plain HTTP endpoint (OpenRouter, vLLM, Ollama)? Use `OpenAICompatibleClient` and skip OpenCode
entirely.

Python 3.10+.

## Quick start

```python
from datetime import date
from decimal import Decimal
from pydantic import BaseModel
import sora_agent
from sora_agent import field

class Invoice(BaseModel):
    """the tax invoice"""
    number: str = field("Invoice number", verbatim=True, critical=True)
    issued: date | None = field("Invoice date")
    customer: str | None = field("Billed customer", verbatim=True, prefixes=["MR.", "MS."])
    total: Decimal | None = field("Grand total including tax", critical=True)
    currency: str | None = field("Currency", choices=["INR", "USD", "EUR"])

result = sora_agent.extract("invoice.pdf", Invoice, gate=sora_agent.Gate(field=80, average=90))

result.data              # Invoice(number='INV-2026-0042', issued=date(2026, 3, 14), ...)
result.verdict.decision  # 'approve'
result.verdict.field_confidence  # {'number': 100, 'total': 100, ...}
```

## Command line

```bash
sora text policy.pdf                                    # page text, no model call
sora extract invoice.pdf --schema myapp.schemas:Invoice --gate 80,90
sora extract policy.pdf --schema myapp:Policy --rules rules.yaml --model opencode-go/kimi-k3.1-pro
```

## Verification: write your own rules

Rules come in three styles. Mix them freely; all of them produce the same `RuleOutcome`.

**Python decorators** for exact business logic:

```python
from sora_agent import rule

@rule(field="total", when="currency == 'INR'")
def total_adds_up(ctx):
    "Total must equal subtotal plus GST"
    return abs(ctx["subtotal"] + ctx["gst"] - ctx["total"]) < 0.01
```

**Plain English**, checked by a judge model against the document (batched into one call):

```python
from sora_agent import NLRule

NLRule("The policy period is exactly one year", field="end_date", severity="block")
```

**YAML** for rules that non-engineers maintain:

```yaml
rules:
  - name: idv_for_motor
    when: insurance_type == 'Motor'
    require: idv > 0 and printed(idv)
    message: Motor policies must print an IDV
  - name: premium_math
    judge: The total premium equals the base premium plus GST.
    severity: reject
```

Expressions are parsed with a strict allow-list (no attribute access, no imports) and can use
`present()`, `printed()`, `diff()`, `matches()`, `min/max/abs/round` and friends.

**Confidence gates** turn per-field scores into a decision. A value that is visibly printed in the
document scores 100 without a model call; everything else is scored by the judge. Every
`critical=True` field must clear `Gate.field`, and the average must clear `Gate.average`.

| Outcome | When |
|---|---|
| `reject` | a rule with `severity="reject"` failed |
| `review` | a `block` rule failed, a gate was missed, a critical field is missing, or the judge was unavailable |
| `approve` | none of the above |

```python
pipe = sora_agent.Pipeline(rules=[total_adds_up, *sora_agent.load_rules("rules.yaml")],
                        gate=sora_agent.Gate(field=80, average=90),
                        judge=sora_agent.Judge(model="opencode-go/qwen4-max"))
result = pipe.run("policy.pdf", Policy)
```

## Real-world documents

```python
ex = sora_agent.Extractor(
    passwords=lambda doc: lookup_passwords(doc.metadata["customer_id"]),  # encrypted PDFs
    vision=True,                     # scanned PDFs -> page images -> vision model
    max_pages=6,                     # text budget; later pages pulled in by field hints
)
result = ex.extract_best(["a.pdf", "b.pdf", "c.pdf"], Policy, target="the insurance policy schedule")
```

* Byte-identical duplicates are dropped before anything else.
* `field(hint=r"total premium")` pulls in a later page when the first pages do not print that field.
* Passwords come from a list, a callable or any object with `passwords_for(document)`.

## Backends

```python
from sora_agent import OpenCodeClient, OpenAICompatibleClient

OpenCodeClient("opencode-go/kimi-k3.1-pro")            # spawns opencode serve
OpenCodeClient(base_url="http://127.0.0.1:4096")       # or use a running server
OpenAICompatibleClient("openai/gpt-5.6-luna", base_url="https://openrouter.ai/api",
                       api_key=..., extra_body={"reasoning": {"effort": "high"}})
```

Anything with a `complete(prompt, *, system, images, model, timeout)` method works; see
`sora_agent.llm.LLMClient`. Tests can use `sora_agent.testing.FakeLLM` so they never call a model.

## Make it yours: extension points

sora owns the generic engine; your application owns its domain. Everything domain-specific is a
hook, so an app can rely on sora entirely and keep only its logic and configuration.

| Hook | Use it for |
|---|---|
| `passwords=` | where encrypted-PDF passwords come from (database, vault, customer DOB) |
| `Normalizers(by_field=..., by_type=...)` | your date formats, currency rules, ID formats |
| `postprocessors=[fn]` | derived fields and domain fixes on the whole record |
| `rules=` / `load_rules()` | your validation policy |
| `events=` | progress into your logs, queue or dashboard |
| `LLMClient` | any model gateway |

## Async and batches

```python
result = await sora_agent.aextract("invoice.pdf", Invoice)
results = await sora_agent.Pipeline().arun_many(paths, Invoice, concurrency=4)  # errors returned, not raised
```

## Documentation

Full guides, the rules cookbook and the API reference: **https://sora.parth.engineer/docs/**.
Runnable examples live in [`examples/`](examples).

## Contributing

Contributions are welcome. See [CONTRIBUTING.md](CONTRIBUTING.md). Please never commit real
documents: every test fixture is generated synthetically at test time.

## License

[Apache-2.0](LICENSE). Copyright 2026 Parth Khandelwal.
