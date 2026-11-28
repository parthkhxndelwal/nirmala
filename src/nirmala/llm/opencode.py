"""OpenCode backend: drive a local ``opencode serve`` (v2 API) as the model gateway.

OpenCode gives you every provider you have signed in to (OpenCode Go/Zen,
GitHub Copilot, OpenAI, Anthropic, local models...) behind one local server,
so nirmala never handles provider API keys itself.

* Text prompts use the stateless ``POST /api/experimental/generate``.
* Prompts with images open a short-lived session with every tool permission
  denied, send the images as file attachments, wait, read the reply and
  delete the session.

When no server URL is given, :class:`OpenCodeClient` starts ``opencode
serve`` on a free localhost port in an empty temporary directory and stops it
on :meth:`close` (or at interpreter exit).
"""

from __future__ import annotations

import atexit
import base64
import contextlib
import json
import logging
import os
import queue
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from ..errors import LLMError
from .base import Completion, Image

logger = logging.getLogger("nirmala.opencode")

DEFAULT_MODEL = "opencode-go/kimi-k3.1-pro"
_READY_RE = re.compile(r"server listening on (\S+)")
_PASSWORD_RE = re.compile(r"server password (\S+)")
_DENY_ALL = [{"action": "*", "resource": "*", "effect": "deny"}]


def parse_model(model: str) -> dict[str, str]:
    """``"provider/model[#variant]"`` -> OpenCode ``Model.Ref``."""
    ref, _, variant = model.partition("#")
    provider, sep, model_id = ref.partition("/")
    if not sep or not provider or not model_id:
        raise ValueError(f"model must look like 'provider/model', got {model!r}")
    out = {"id": model_id, "providerID": provider}
    if variant:
        out["variant"] = variant
    return out


def find_opencode_binary(explicit: str | None = None) -> str:
    """Locate the real ``opencode`` executable (npm shims resolved on Windows)."""
    candidate = explicit or os.getenv("NIRMALA_OPENCODE_BIN") or shutil.which("opencode")
    if not candidate:
        raise LLMError(
            "opencode is not installed. Install it (https://opencode.ai) and sign in, "
            "or pass base_url= for a running server."
        )
    path = Path(candidate)
    if sys.platform == "win32" and path.suffix.lower() in {".cmd", ".ps1", ""}:
        for rel in (
            "node_modules/@opencode/cli/bin/opencode.exe",
            "node_modules/opencode-ai/bin/opencode.exe",
        ):
            exe = path.parent / rel
            if exe.exists():
                return str(exe)
    return str(path)


class _Server:
    """A spawned ``opencode serve`` process."""

    def __init__(self, binary: str, startup_timeout: float) -> None:
        self.workdir = tempfile.mkdtemp(prefix="nirmala-opencode-")
        port = _free_port()
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        self.proc = subprocess.Popen(
            [binary, "serve", "--hostname", "127.0.0.1", "--port", str(port)],
            cwd=self.workdir,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            text=True,
            creationflags=creationflags,
        )
        lines: queue.Queue[str | None] = queue.Queue()

        def pump() -> None:
            assert self.proc.stdout is not None
            for line in self.proc.stdout:
                lines.put(line)
            lines.put(None)

        threading.Thread(target=pump, daemon=True).start()
        self.url: str | None = None
        self.password: str | None = None
        deadline = time.monotonic() + startup_timeout
        while time.monotonic() < deadline and not (self.url and self.password):
            try:
                line = lines.get(timeout=0.25)
            except queue.Empty:
                continue
            if line is None:
                break
            if m := _READY_RE.search(line):
                self.url = m.group(1).rstrip("/")
            if m := _PASSWORD_RE.search(line):
                self.password = m.group(1)
        if not self.url:
            self.stop()
            raise LLMError("opencode serve did not report a listening URL in time")
        atexit.register(self.stop)

    def stop(self) -> None:
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        shutil.rmtree(self.workdir, ignore_errors=True)


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


class OpenCodeClient:
    """:class:`~nirmala.llm.LLMClient` backed by OpenCode.

    Args:
        model: ``"provider/model"`` (optionally ``#variant``), e.g.
            ``"opencode-go/kimi-k3.1-pro"``.  Defaults to ``NIRMALA_MODEL`` or
            :data:`DEFAULT_MODEL`.
        base_url: A running server (``OPENCODE_SERVER_URL`` if unset).  When
            neither is given the client spawns one.
        password: The server password (``OPENCODE_SERVER_PASSWORD``).
        timeout: Default per-request timeout in seconds.
    """

    def __init__(
        self,
        model: str | None = None,
        *,
        base_url: str | None = None,
        password: str | None = None,
        binary: str | None = None,
        timeout: float = 120.0,
        startup_timeout: float = 60.0,
    ) -> None:
        self.model = model or os.getenv("NIRMALA_MODEL") or DEFAULT_MODEL
        parse_model(self.model)
        self.timeout = timeout
        self._base_url = (base_url or os.getenv("OPENCODE_SERVER_URL") or "").rstrip("/") or None
        self._password = password or os.getenv("OPENCODE_SERVER_PASSWORD")
        self._binary = binary
        self._startup_timeout = startup_timeout
        self._server: _Server | None = None
        self._lock = threading.Lock()

    # ── lifecycle ─────────────────────────────────────────────────────────

    def _ensure_server(self) -> str:
        if self._base_url:
            return self._base_url
        with self._lock:
            if self._server is None:
                logger.info("starting opencode serve")
                self._server = _Server(find_opencode_binary(self._binary), self._startup_timeout)
                self._password = self._server.password
            assert self._server.url
            return self._server.url

    def close(self) -> None:
        if self._server is not None:
            self._server.stop()
            self._server = None

    def __enter__(self) -> OpenCodeClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # ── HTTP ──────────────────────────────────────────────────────────────

    def _request(
        self, method: str, path: str, body: Any = None, *, timeout: float | None = None
    ) -> Any:
        url = self._ensure_server() + path
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if self._password:
            token = base64.b64encode(f"opencode:{self._password}".encode()).decode()
            headers["Authorization"] = f"Basic {token}"
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout or self.timeout) as resp:
                raw = resp.read()
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode(errors="replace")
            with contextlib.suppress(Exception):
                detail = json.loads(detail).get("message", detail)
            raise LLMError(f"opencode {method} {path} failed: HTTP {exc.code}: {detail}") from exc
        except Exception as exc:
            raise LLMError(f"opencode {method} {path} failed: {exc}") from exc
        if not raw:
            return None
        return json.loads(raw.decode())

    # ── LLMClient ─────────────────────────────────────────────────────────

    def complete(
        self,
        prompt: str,
        *,
        system: str | None = None,
        images: Sequence[Image] = (),
        model: str | None = None,
        timeout: float | None = None,
    ) -> Completion:
        ref = parse_model(model or self.model)
        text = f"{system.strip()}\n\n{prompt}" if system else prompt
        if not images:
            body = self._request(
                "POST",
                "/api/experimental/generate",
                {"prompt": text, "model": ref},
                timeout=timeout,
            )
            reply = ((body or {}).get("data") or {}).get("text") or ""
            return Completion(reply, model=model or self.model)
        return self._session_complete(text, images, ref, timeout)

    def _session_complete(
        self, text: str, images: Sequence[Image], ref: dict, timeout: float | None
    ) -> Completion:
        session = self._request(
            "POST",
            "/api/session",
            {"title": "nirmala", "model": ref, "permissions": _DENY_ALL},
            timeout=timeout,
        )
        session_id = session["data"]["id"]
        try:
            files = [{"uri": img.data_uri, "name": img.name} for img in images]
            self._request(
                "POST",
                f"/api/session/{session_id}/prompt",
                {"text": text, "files": files},
                timeout=timeout,
            )
            self._request(
                "POST", f"/api/experimental/session/{session_id}/wait", {}, timeout=timeout
            )
            messages = self._request("GET", f"/api/session/{session_id}/message", timeout=timeout)
            reply, usage = _assistant_text((messages or {}).get("data") or [])
        finally:
            try:
                self._request("DELETE", f"/api/session/{session_id}", timeout=30)
            except LLMError:
                logger.debug("could not delete opencode session %s", session_id)
        return Completion(reply, model=f"{ref['providerID']}/{ref['id']}", usage=usage)

    async def acomplete(self, prompt: str, **kwargs: Any) -> Completion:
        import asyncio

        return await asyncio.to_thread(self.complete, prompt, **kwargs)


def _assistant_text(messages: list[dict]) -> tuple[str, dict]:
    for message in messages:  # newest first
        if message.get("type") != "assistant":
            continue
        parts = [c.get("text", "") for c in message.get("content") or [] if c.get("type") == "text"]
        return "".join(parts).strip(), message.get("tokens") or {}
    raise LLMError("opencode session finished without an assistant reply")
