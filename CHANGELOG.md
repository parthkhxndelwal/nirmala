# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/).

## [0.1.0] - 2026-11-29 (sora-agent)

Renamed from `nirmala`: install `sora-agent`, import `sora_agent`, CLI `sora`,
base error `SoraError`, env vars `SORA_*`. No behaviour changes.

## nirmala [0.1.0] - 2026-11-28

First public release, extracted from a production insurance-document pipeline.

### Added

- `Extractor`: PDF to Pydantic model, with page budgeting, field `hint` pages, vision fallback for
  scans, encrypted-PDF unlocking, duplicate removal and target-document selection.
- Grounding: verbatim snapping (with printed prefixes), choice snapping, number and date
  normalization, and pluggable `Normalizers` and post-processors.
- Decisions: `@rule` functions, plain-English `NLRule`s, YAML rules with a safe expression
  language, a fail-closed `Judge`, confidence `Gate`s and `Verdict`s.
- Backends: `OpenCodeClient` (auto-spawned `opencode serve`, v2 API) and `OpenAICompatibleClient`.
- `Pipeline`, `extract` / `aextract`, `arun_many` for concurrent batches.
- `sora` CLI (`text`, `extract`).
- `sora_agent.testing.FakeLLM`.

[0.1.0]: https://github.com/parthkhxndelwal/sora-agent/releases/tag/v0.1.0
