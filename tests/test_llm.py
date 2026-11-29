import json
import os
from unittest.mock import patch

import pytest

from sora_agent import Image, LLMError, OpenAICompatibleClient, OpenCodeClient
from sora_agent.llm.opencode import _assistant_text, parse_model


def test_parse_model():
    assert parse_model("opencode-go/kimi-k3.1-pro") == {
        "id": "kimi-k3.1-pro",
        "providerID": "opencode-go",
    }
    assert parse_model("openai/gpt#high")["variant"] == "high"
    with pytest.raises(ValueError):
        parse_model("no-provider")


def test_assistant_text_picks_newest_assistant():
    msgs = [
        {"type": "idle"},
        {
            "type": "assistant",
            "content": [{"type": "reasoning", "text": "hmm"}, {"type": "text", "text": "OK"}],
            "tokens": {"input": 3},
        },
        {"type": "user"},
    ]
    assert _assistant_text(msgs) == ("OK", {"input": 3})
    with pytest.raises(LLMError):
        _assistant_text([{"type": "user"}])


class _Resp:
    def __init__(self, body):
        self.body = body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self):
        return b"" if self.body is None else json.dumps(self.body).encode()


def test_opencode_text_uses_generate_with_basic_auth():
    seen = []

    def fake(req, timeout):
        seen.append((req.get_method(), req.full_url, req.headers.get("Authorization"), req.data))
        return _Resp({"data": {"text": '{"a": 1}'}})

    client = OpenCodeClient("opencode-go/m", base_url="http://127.0.0.1:1", password="pw")
    with patch("urllib.request.urlopen", side_effect=fake):
        out = client.complete("hi", system="sys")
    assert out.text == '{"a": 1}'
    method, url, auth, data = seen[0]
    assert (method, url) == ("POST", "http://127.0.0.1:1/api/experimental/generate")
    assert auth.startswith("Basic ")
    body = json.loads(data)
    assert body["model"] == {"id": "m", "providerID": "opencode-go"} and body["prompt"].startswith(
        "sys"
    )


def test_opencode_images_use_a_locked_down_session():
    calls = []

    def fake(req, timeout):
        calls.append(
            (
                req.get_method(),
                req.full_url.split("1:1")[1],
                json.loads(req.data) if req.data else None,
            )
        )
        path = calls[-1][1]
        if path == "/api/session":
            return _Resp({"data": {"id": "ses_1"}})
        if path.endswith("/message"):
            return _Resp(
                {"data": [{"type": "assistant", "content": [{"type": "text", "text": "INV-1"}]}]}
            )
        return _Resp(None)

    client = OpenCodeClient("p/m", base_url="http://127.0.0.1:1")
    with patch("urllib.request.urlopen", side_effect=fake):
        out = client.complete("read", images=[Image("QUJD", "image/png", "a.png")])
    assert out.text == "INV-1"
    paths = [c[1] for c in calls]
    assert paths == [
        "/api/session",
        "/api/session/ses_1/prompt",
        "/api/experimental/session/ses_1/wait",
        "/api/session/ses_1/message",
        "/api/session/ses_1",
    ]
    assert calls[0][2]["permissions"] == [{"action": "*", "resource": "*", "effect": "deny"}]
    assert calls[1][2]["files"][0]["uri"] == "data:image/png;base64,QUJD"
    assert calls[-1][0] == "DELETE"


def test_openai_compatible_payload_and_retry():
    import urllib.error

    attempts = []

    def fake(req, timeout):
        attempts.append(json.loads(req.data))
        if len(attempts) == 1:
            raise urllib.error.HTTPError(req.full_url, 503, "busy", {}, None)
        return _Resp({"choices": [{"message": {"content": "ok"}}], "model": "m"})

    client = OpenAICompatibleClient(
        "m", base_url="https://x/api", api_key="k", extra_body={"reasoning": {"effort": "low"}}
    )
    with patch("urllib.request.urlopen", side_effect=fake), patch("time.sleep"):
        out = client.complete("p", images=[Image("QQ==")])
    assert out.text == "ok" and len(attempts) == 2
    assert attempts[0]["reasoning"] == {"effort": "low"}
    assert attempts[0]["messages"][0]["content"][1]["image_url"]["url"].startswith(
        "data:image/jpeg"
    )


@pytest.mark.opencode
def test_live_opencode_roundtrip():  # pragma: no cover - needs a signed-in opencode
    model = os.getenv("SORA_TEST_MODEL", "opencode-go/kimi-k3.1-pro")
    with OpenCodeClient(model) as client:
        assert "ok" in client.complete('Reply with only: {"ok": true}').text
