"""``nirmala`` command line.

nirmala text policy.pdf                       # page text, no model call
nirmala extract invoice.pdf --schema app.schemas:Invoice
nirmala extract policy.pdf --schema app:Policy --rules rules.yaml --gate 80,90
"""

from __future__ import annotations

import argparse
import importlib
import json
import sys
from pathlib import Path
from typing import Any

from ._version import __version__


def _load_schema(spec: str) -> Any:
    module_name, _, attr = spec.partition(":")
    if not attr:
        raise SystemExit("--schema must look like 'package.module:ClassName'")
    sys.path.insert(0, str(Path.cwd()))
    return getattr(importlib.import_module(module_name), attr)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="nirmala", description="Grounded, verifiable document extraction."
    )
    parser.add_argument("--version", action="version", version=f"nirmala {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    text = sub.add_parser("text", help="print the text of each page")
    text.add_argument("file")
    text.add_argument("--password", action="append", default=[])

    ext = sub.add_parser("extract", help="extract a schema (and optionally verify it)")
    ext.add_argument("file")
    ext.add_argument("--schema", required=True, help="package.module:ClassName")
    ext.add_argument("--model", help="provider/model for OpenCode, e.g. opencode-go/kimi-k3.1-pro")
    ext.add_argument("--rules", help="YAML rules file")
    ext.add_argument("--gate", help="FIELD,AVERAGE thresholds, e.g. 80,90")
    ext.add_argument("--password", action="append", default=[])
    ext.add_argument("--opencode-url", help="use a running opencode server instead of spawning one")

    args = parser.parse_args(argv)
    if args.command == "text":
        from .documents import Document

        doc = Document.open(args.file).unlock(args.password)
        for page in doc.pages():
            print(f"--- PAGE {page.number} ---\n{page.text}\n")
        return 0

    from .decisions import Gate, load_rules
    from .llm import OpenCodeClient
    from .pipeline import extract

    schema = _load_schema(args.schema)
    rules = load_rules(Path(args.rules)) if args.rules else []
    gate = None
    if args.gate:
        field_t, _, avg_t = args.gate.partition(",")
        gate = Gate(field=int(field_t), average=int(avg_t or field_t))
    with OpenCodeClient(args.model, base_url=args.opencode_url) as llm:
        result = extract(
            args.file, schema, llm=llm, rules=rules, gate=gate, passwords=args.password
        )
    print(json.dumps(result.to_dict(), indent=2, default=str))
    return 0 if result.ok else 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
