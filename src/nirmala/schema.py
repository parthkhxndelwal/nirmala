"""Schemas are plain Pydantic models; :func:`field` adds extraction hints.

.. code-block:: python

    from pydantic import BaseModel
    from nirmala import field

    class Invoice(BaseModel):
        number: str = field("Invoice number as printed", verbatim=True)
        total: Decimal | None = field("Grand total including tax")
        currency: str | None = field("ISO currency", choices=["INR", "USD", "EUR"])
"""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, Field
from pydantic.fields import FieldInfo

_KEY = "nirmala"


def field(
    description: str = "",
    *,
    default: Any = None,
    verbatim: bool = False,
    prefixes: Sequence[str] = (),
    choices: Sequence[str] | None = None,
    hint: str | None = None,
    normalize: Callable[..., Any] | None = None,
    critical: bool = False,
    instructions: str | None = None,
    **kwargs: Any,
) -> Any:
    """A Pydantic ``Field`` carrying nirmala's extraction options.

    Args:
        description: What the model should extract (goes into the prompt).
        verbatim: Snap the value to the exact printed text.
        prefixes: Printed prefixes to keep when snapping (e.g. honorifics).
        choices: Allowed values; answers are snapped to one or set to ``None``.
        hint: Regex for a page that carries this field (see ``select_pages``).
        normalize: ``(value, ctx) -> value`` (or ``value -> value``) for this field.
        critical: Must be present and confidently verified for auto-approval.
        instructions: Extra per-field rules for the model.
    """
    options = {
        "verbatim": verbatim,
        "prefixes": list(prefixes),
        "choices": list(choices) if choices is not None else None,
        "hint": hint,
        "critical": critical,
        "instructions": instructions,
    }
    extra = _Extra(options, normalize, kwargs.pop("json_schema_extra", None))
    if "default_factory" not in kwargs:
        kwargs["default"] = default
    return Field(description=description or None, json_schema_extra=extra, **kwargs)


class _Extra:
    """Carries nirmala options on a field; pydantic calls it while building JSON Schema."""

    def __init__(
        self, options: dict[str, Any], normalize: Callable[..., Any] | None, user: Any
    ) -> None:
        self.options = options
        self.normalize = normalize
        self.user = user

    def __call__(self, schema: dict[str, Any]) -> None:
        schema[_KEY] = {k: v for k, v in self.options.items() if v not in (None, False, [])}
        if callable(self.user):
            self.user(schema)
        elif isinstance(self.user, dict):
            schema.update(self.user)


@dataclass(frozen=True)
class FieldSpec:
    """Everything nirmala knows about one schema field."""

    name: str
    annotation: Any
    description: str
    required: bool
    verbatim: bool = False
    prefixes: tuple[str, ...] = ()
    choices: tuple[str, ...] | None = None
    hint: str | None = None
    critical: bool = False
    instructions: str | None = None
    normalize: Callable[..., Any] | None = None


def field_specs(schema: type[BaseModel]) -> list[FieldSpec]:
    specs: list[FieldSpec] = []
    for name, info in schema.model_fields.items():
        specs.append(_spec(name, info))
    return specs


def _spec(name: str, info: FieldInfo) -> FieldSpec:
    extra = info.json_schema_extra
    opts: dict[str, Any] = dict(extra.options) if isinstance(extra, _Extra) else {}
    choices = opts.get("choices")
    return FieldSpec(
        name=name,
        annotation=info.annotation,
        description=info.description or "",
        required=info.is_required(),
        verbatim=bool(opts.get("verbatim")),
        prefixes=tuple(opts.get("prefixes") or ()),
        choices=tuple(choices) if choices is not None else None,
        hint=opts.get("hint"),
        critical=bool(opts.get("critical")),
        instructions=opts.get("instructions"),
        normalize=extra.normalize if isinstance(extra, _Extra) else None,
    )


def _type_name(annotation: Any) -> str:
    text = getattr(annotation, "__name__", None) or str(annotation)
    return (
        text.replace("typing.", "")
        .replace("decimal.Decimal", "number")
        .replace("Decimal", "number")
    )


def build_prompt(
    schema: type[BaseModel],
    *,
    instructions: str | None = None,
    document_text: str | None = None,
) -> str:
    """The extraction prompt for *schema*: one line per field plus the document."""
    lines = []
    for spec in field_specs(schema):
        line = f'- "{spec.name}" ({_type_name(spec.annotation)})'
        if spec.description:
            line += f": {spec.description}"
        if spec.choices:
            line += f" One of: {json.dumps(list(spec.choices))}."
        if spec.verbatim:
            line += " Copy exactly as printed."
        if spec.instructions:
            line += f" {spec.instructions}"
        lines.append(line)
    nested = schema.model_json_schema().get("$defs")
    parts = [
        "Extract the following fields from the document and return ONLY one JSON object "
        "with exactly these keys. Use null for anything not printed in the document; never guess.",
        "Dates as YYYY-MM-DD. Amounts as plain numbers without currency symbols or separators.",
        "Fields:",
        "\n".join(lines),
    ]
    if nested:
        parts.append("Nested object schemas (JSON Schema):\n" + json.dumps(nested, default=str))
    if instructions:
        parts.append("Additional instructions:\n" + instructions.strip())
    if document_text is not None:
        parts.append("DOCUMENT:\n" + document_text)
    else:
        parts.append("The document is attached as page images.")
    return "\n\n".join(parts)
