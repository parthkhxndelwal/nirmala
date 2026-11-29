"""Document intake: open, decrypt, dedupe, read text, pick pages, render images."""

from __future__ import annotations

import base64
import hashlib
import io
import logging
import os
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Union

from .errors import DocumentError, PasswordRequired
from .providers import PasswordSource, resolve_passwords

logger = logging.getLogger("sora_agent.documents")

#: A scan prints no text on its first pages; stop probing after this many.
SCANNED_PROBE_PAGES = 3


@dataclass(frozen=True)
class Page:
    """One page of extracted text (1-based ``number``)."""

    number: int
    text: str


@dataclass
class Document:
    """A PDF held in memory.

    Build one with :meth:`Document.open` (path, bytes or file object).
    ``metadata`` is yours: put ids, filenames or anything your
    :class:`~sora_agent.providers.PasswordProvider` needs.
    """

    content: bytes
    name: str = "document.pdf"
    metadata: dict[str, Any] = field(default_factory=dict)
    password: str | None = None

    @classmethod
    def open(cls, source: DocumentSource, *, name: str | None = None, **metadata: Any) -> Document:
        if isinstance(source, Document):
            return source
        if isinstance(source, (str, os.PathLike)):
            path = Path(source)
            try:
                content = path.read_bytes()
            except OSError as exc:
                raise DocumentError(f"cannot read {path}: {exc}") from exc
            return cls(content, name or path.name, dict(metadata))
        if isinstance(source, (bytes, bytearray, memoryview)):
            return cls(bytes(source), name or "document.pdf", dict(metadata))
        if hasattr(source, "read"):
            data = source.read()
            guessed = os.path.basename(getattr(source, "name", "") or "") or "document.pdf"
            return cls(bytes(data), name or guessed, dict(metadata))
        raise TypeError(f"unsupported document source: {type(source).__name__}")

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.content).hexdigest()

    # ── security ──────────────────────────────────────────────────────────

    def is_encrypted(self) -> bool:
        """True when the PDF needs a user password to open."""
        import pypdfium2 as pdfium

        try:
            pdfium.PdfDocument(self.content).close()
            return False
        except Exception as exc:  # PdfiumError
            return "password" in str(exc).lower()

    def unlock(self, passwords: PasswordSource = None) -> Document:
        """Return ``self`` once opened, trying each candidate password.

        Raises :class:`PasswordRequired` when the file is encrypted and no
        candidate works.  An unencrypted file is returned unchanged.
        """
        if self.password is not None or not self.is_encrypted():
            return self
        import pypdfium2 as pdfium

        candidates = resolve_passwords(passwords, self)
        for candidate in candidates:
            try:
                pdfium.PdfDocument(self.content, password=candidate).close()
            except Exception:
                continue
            self.password = candidate
            return self
        raise PasswordRequired(self.name, tried=len(candidates))

    def broken_reason(self) -> str | None:
        """Why this file cannot be a readable PDF, or ``None`` when it looks fine."""
        if not self.content:
            return "empty file"
        if b"%PDF" not in self.content[:1024]:
            return "not a PDF (missing %PDF header)"
        return None

    # ── text ──────────────────────────────────────────────────────────────

    def pages(self, max_text_pages: int | None = None, max_chars: int | None = None) -> list[Page]:
        """Extract text page by page, releasing each page as it goes.

        With ``max_text_pages`` a scanned file (no text on its first
        :data:`SCANNED_PROBE_PAGES` pages) stops early, and at most
        ``2 * max_text_pages`` pages are examined.
        """
        import pdfplumber

        out: list[Page] = []
        collected = 0
        try:
            with pdfplumber.open(io.BytesIO(self.content), password=self.password or "") as pdf:
                for number, page in enumerate(pdf.pages, start=1):
                    try:
                        text = page.extract_text() or ""
                    finally:
                        _release(page)
                    text = re.sub(r"\n{3,}", "\n\n", text).strip()
                    if text:
                        out.append(Page(number, text))
                        collected += len(text)
                    if max_chars is not None and collected >= max_chars:
                        break
                    if max_text_pages is None:
                        continue
                    if len(out) >= max_text_pages:
                        break
                    if not out and number >= SCANNED_PROBE_PAGES:
                        break
                    if number >= 2 * max_text_pages:
                        break
        except Exception as exc:
            if "password" in str(exc).lower() or type(exc).__name__ == "PDFPasswordIncorrect":
                raise PasswordRequired(self.name) from exc
            raise DocumentError(f"cannot read text from {self.name}: {exc}") from exc
        return out

    # ── images ────────────────────────────────────────────────────────────

    def render_jpeg(
        self, max_pages: int = 5, *, max_dim: int = 1568, quality: int = 70
    ) -> list[str]:
        """Render the first pages to base64 JPEGs (for vision models)."""
        import pypdfium2 as pdfium
        from PIL import Image

        try:
            pdf = pdfium.PdfDocument(self.content, password=self.password)
        except Exception as exc:
            raise DocumentError(f"cannot render {self.name}: {exc}") from exc
        images: list[str] = []
        try:
            for index in range(min(max_pages, len(pdf))):
                page = pdf[index]
                try:
                    image = page.render(scale=2.0).to_pil()
                finally:
                    page.close()
                width, height = image.size
                longest = max(width, height)
                if longest > max_dim:
                    factor = max_dim / float(longest)
                    image = image.resize(
                        (int(width * factor), int(height * factor)), Image.Resampling.LANCZOS
                    )
                buffer = io.BytesIO()
                image.convert("RGB").save(buffer, format="JPEG", quality=quality)
                images.append(base64.b64encode(buffer.getvalue()).decode())
        finally:
            pdf.close()
        return images


DocumentSource = Union[str, os.PathLike, bytes, bytearray, memoryview, Document, Any]


def _release(page: Any) -> None:
    release = getattr(page, "close", None) or getattr(page, "flush_cache", None)
    if release is not None:
        try:
            release()
        except Exception:  # pragma: no cover - memory release must never fail extraction
            logger.debug("could not release pdfplumber page", exc_info=True)


def dedupe(documents: Iterable[Document]) -> list[Document]:
    """Drop byte-identical documents, keeping the first of each."""
    seen: set[str] = set()
    unique: list[Document] = []
    for doc in documents:
        digest = doc.sha256
        if digest in seen:
            logger.info("skipping duplicate document %s", doc.name)
            continue
        seen.add(digest)
        unique.append(doc)
    return unique


def select_pages(
    pages: Sequence[Page],
    *,
    max_pages: int = 6,
    hints: Sequence[str | re.Pattern[str]] = (),
    extra_pages: int = 2,
) -> list[Page]:
    """Keep the first ``max_pages`` text pages, then pull in later pages for missing hints.

    Each *hint* is a regex for something the schema needs (a totals table, a
    signature block...).  When no kept page matches a hint, the first later
    page that does is added (up to ``extra_pages`` in total), in page order.
    """
    text_pages = [p for p in pages if p.text.strip()]
    kept = list(text_pages[:max_pages])
    later = text_pages[max_pages:]
    extra: list[Page] = []
    for hint in hints:
        if len(extra) >= extra_pages:
            break
        pattern = re.compile(hint, re.IGNORECASE) if isinstance(hint, str) else hint
        if any(pattern.search(p.text) for p in kept + extra):
            continue
        found = next((p for p in later if p not in extra and pattern.search(p.text)), None)
        if found is not None:
            extra.append(found)
    return kept + sorted(extra, key=lambda p: p.number)


def join_pages(pages: Sequence[Page], max_chars: int = 30000) -> str:
    """The text shown to the model: ``--- PAGE n ---`` blocks, truncated."""
    text = "\n\n".join(f"--- PAGE {p.number} ---\n{p.text}" for p in pages)
    if len(text) > max_chars:
        text = text[:max_chars] + "\n\n[TRUNCATED]"
    return text
