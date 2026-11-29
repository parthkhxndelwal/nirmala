# Contributing to sora

Thanks for helping. Bug reports, docs fixes, new examples and features are all welcome.

## Development setup

```bash
git clone https://github.com/parthkhxndelwal/sora-agent
cd sora
python -m venv .venv && . .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -e ".[dev,docs]"
```

## Before you open a pull request

```bash
ruff check src tests examples
ruff format src tests examples
mypy src
pytest
```

* Tests never call a real model: use `sora_agent.testing.FakeLLM`.
* Live OpenCode tests are marked `@pytest.mark.opencode` and skipped by default. Run them with
  `pytest -m opencode` if you have a signed-in OpenCode install.
* **Never commit real documents.** Every PDF fixture is generated at test time in
  `tests/conftest.py` from synthetic text. Pull requests that add real customer, financial or
  personal documents will be closed and the history rewritten.
* Add a line to `CHANGELOG.md` under an "Unreleased" heading.
* Keep the core dependency-light. New heavy dependencies belong behind an extra.

## Design principles

1. A model answer is a claim, not a fact: ground it.
2. Fail closed: no error path may produce an approval.
3. The library stays generic. Domain logic (an industry's fields, a company's rules) belongs in
   hooks, examples or the application, not in the core.

## Releasing (maintainers)

1. Bump `src/sora_agent/_version.py` and move the changelog entries under the new version.
2. Tag `vX.Y.Z` and push the tag. The `release` workflow builds the package and publishes it to
   PyPI through trusted publishing.

By contributing you agree that your contributions are licensed under the Apache License 2.0.
