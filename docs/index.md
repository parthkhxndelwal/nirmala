# Sora

**The data agent for your CRM**, built on grounded, verifiable document extraction. PDFs in; typed Pydantic models and an auditable
verdict out.

```python
import sora_agent
result = sora_agent.extract("invoice.pdf", Invoice, gate=sora_agent.Gate())
result.data, result.verdict.decision   # (Invoice(...), "approve")
```

sora is built on two rules learned from running document extraction in production:

1. **A model's answer is a claim, not a fact.** Every value is snapped to the printed text,
   normalized and checked before it is accepted.
2. **Fail closed.** If the model is down, unsure or contradicted, the record goes to review.
   No error path can produce an approval.

## Where to go next

- [Getting started](getting-started.md): install, sign in to OpenCode, first extraction.
- [Schemas](guides/schemas.md): field options, normalization, nested models.
- [Rules & decisions](guides/rules.md): decorators, plain-English rules, YAML, confidence gates.
- [Real-world PDFs](guides/documents.md): scans, passwords, duplicates, picking the right file.
- [Backends](guides/backends.md): OpenCode, OpenAI-compatible endpoints, your own client.
- [Extending sora](guides/extending.md): plug in your passwords, normalizers and events.
