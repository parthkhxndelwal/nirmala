# Sora — rename & agent plan (draft, not executed)

## Decisions (from Parth)
| Area | Decision |
|---|---|
| Package | `pip install sora-agent`, `import sora_agent` (`sora` is taken on PyPI) |
| Old `nirmala` 0.1.0 | Leave untouched |
| Repo | Rename `parthkhxndelwal/nirmala` → `parthkhxndelwal/sora-agent` (GitHub redirects) |
| Domain | `sora.parth.engineer`, docs at `/docs/`; nirmala subdomain retired |
| Launch scope | Rebrand now; MCP + skills shown as roadmap |
| Shape | Python lib + agent runtime first (UI later) |
| Agent brain | Local agent CLIs (claude / codex / opencode) via a driver registry, OpenMausBot-style |
| v1 jobs | Owner-built custom record pipelines (Sora interviews in plain business language), Doc → CRM record, data hygiene |
| CRMs | Generic MCP client only (no CRM-specific code yet) |
| Pipeline form | Declarative spec (YAML), deterministic runtime, versioned & replayable |
| CRM writes | `approve` auto-writes; `review` queued for the owner; `reject`/errors never write |
| Skills | `SKILL.md` folders (frontmatter + optional schemas/scripts) |
| Interface | Local web UI (chat + review queue) |

## Architecture
- **Orchestrator agent**:
  - Runs through a CLI driver.
  - Talks to the owner and reads the CRM schema over MCP.
  - Drafts a pipeline spec and asks questions until the spec is unambiguous, then shows it for approval.
- **Workers**:
  - Each worker does one job and has a typed in/out contract.
  - Extraction is the LLM worker.
  - Grounding, rules and the gate stay the existing deterministic engine.
  - Hygiene workers (dedupe, normalise) are deterministic, with LLM suggestions.
- **Fail-closed invariant**:
  - Any worker error, timeout or malformed output becomes `review` or `reject`, never `approve`.
  - Only the gate can emit `approve`.
- **Runtime**: asyncio, with documents processed in parallel and the stages of each document run in order.

## Milestones
1. Rename (code, docs, landing, CI, PyPI trusted publisher, repo, DNS). Each outward step needs approval.
2. Driver registry plus a generic MCP client (list and read records, write behind the gate).
3. Pipeline spec schema plus a runtime that wraps today's engine.
4. Orchestrator interview loop plus a skills loader.
5. Local web UI: chat, spec preview, review queue.

## Open questions
- Is a driver for the Anthropic API also needed (CI, headless use)?
- How is the pipeline spec triggered: on demand, on a schedule, or by CRM webhooks?
- Which skill ships first (invoices? contact dedupe?)?
