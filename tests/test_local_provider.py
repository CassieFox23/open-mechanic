from __future__ import annotations

import http.client
import io
import json
import urllib.error
import urllib.request
from types import SimpleNamespace
from typing import Any

import pytest

from open_mechanic.ai import diagnose
from open_mechanic.ai.diagnose import (
    DISCLAIMER,
    DiagnosisAIOutput,
    DiagnosticEngine,
    DiagnosticError,
    EstimatedCostUsd,
    local_response_schema,
)
from open_mechanic.ai.prompts import DIAGNOSTIC_SYSTEM_PROMPT, format_diagnostic_prompt
from open_mechanic.db.models import VehicleProfile
from open_mechanic.dtc import DTCCode

FALLBACK_SUMMARY = "Diagnosis unavailable - could not parse AI response"


class _FakeHTTPResponse:
    def __init__(self, body: bytes) -> None:
        self._body = body

    def read(self) -> bytes:
        return self._body

    def __enter__(self) -> _FakeHTTPResponse:
        return self

    def __exit__(self, *exc_info: object) -> None:
        return None


class _FakeUrlopen:
    def __init__(self, replies: list[bytes | Exception]) -> None:
        self._replies = replies
        self.requests: list[urllib.request.Request] = []
        self.timeouts: list[float | None] = []

    def __call__(
        self, request: urllib.request.Request, timeout: float | None = None
    ) -> _FakeHTTPResponse:
        self.requests.append(request)
        self.timeouts.append(timeout)
        reply = self._replies[min(len(self.requests) - 1, len(self._replies) - 1)]
        if isinstance(reply, Exception):
            raise reply
        return _FakeHTTPResponse(reply)


def _vehicle() -> VehicleProfile:
    return VehicleProfile(year=2018, make="Ford", model="F-150", mileage=85000, vin=None)


def _dtcs() -> list[DTCCode]:
    return [
        DTCCode(
            code="P0420",
            description="Catalyst system efficiency below threshold",
            status="confirmed",
            severity="warning",
            category="emissions",
        )
    ]


def _diagnosis_output(summary: str) -> DiagnosisAIOutput:
    return DiagnosisAIOutput(
        severity="warning",
        summary=summary,
        likely_causes=["Cause A", "Cause B"],
        repair_steps=["Step A", "Step B"],
        estimated_cost_usd=EstimatedCostUsd(low=100, high=500),
        diy_feasible=False,
        diy_difficulty="moderate",
        urgency="soon",
    )


def _chat_reply(content: object) -> bytes:
    return json.dumps({"choices": [{"message": {"content": content}}]}).encode()


def _good_reply(summary: str) -> bytes:
    return _chat_reply(_diagnosis_output(summary).model_dump_json())


def _local_env(monkeypatch: pytest.MonkeyPatch, url: str = "http://127.0.0.1:8080/v1/") -> None:
    monkeypatch.setenv("OPEN_MECHANIC_AI_PROVIDER", "local")
    monkeypatch.setenv("OPEN_MECHANIC_LOCAL_URL", url)
    monkeypatch.setenv("OPEN_MECHANIC_LOCAL_MODEL", "qwen-test")


def _patch_urlopen(
    monkeypatch: pytest.MonkeyPatch, replies: list[bytes | Exception]
) -> _FakeUrlopen:
    fake = _FakeUrlopen(replies)
    monkeypatch.setattr(diagnose, "_LOCAL_OPENER", SimpleNamespace(open=fake))
    return fake


def test_provider_defaults_to_anthropic(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")

    engine = DiagnosticEngine()

    assert engine._provider == "anthropic"


def test_provider_comes_from_env_and_is_normalized(monkeypatch: pytest.MonkeyPatch) -> None:
    _local_env(monkeypatch)
    monkeypatch.setenv("OPEN_MECHANIC_AI_PROVIDER", "  LOCAL ")
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)

    engine = DiagnosticEngine()

    assert engine._provider == "local"
    assert engine._client is None


def test_provider_argument_overrides_env(monkeypatch: pytest.MonkeyPatch) -> None:
    _local_env(monkeypatch)
    monkeypatch.setenv("OPEN_MECHANIC_AI_PROVIDER", "anthropic")

    engine = DiagnosticEngine(provider="Local")

    assert engine._provider == "local"


def test_provider_argument_selects_anthropic_over_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPEN_MECHANIC_AI_PROVIDER", "local")

    engine = DiagnosticEngine(api_key="test-key", provider="anthropic")

    assert engine._provider == "anthropic"


def test_provider_rejects_unknown_value(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPEN_MECHANIC_AI_PROVIDER", "openai")

    with pytest.raises(ValueError, match="anthropic, local"):
        DiagnosticEngine(api_key="test-key")


def test_local_requires_url(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPEN_MECHANIC_LOCAL_MODEL", "qwen-test")

    with pytest.raises(ValueError, match="OPEN_MECHANIC_LOCAL_URL"):
        DiagnosticEngine(provider="local")


@pytest.mark.parametrize("url", ["127.0.0.1:8080/v1", "file:///etc/passwd", "ftp://host/v1"])
def test_local_rejects_non_http_url(monkeypatch: pytest.MonkeyPatch, url: str) -> None:
    monkeypatch.setenv("OPEN_MECHANIC_LOCAL_URL", url)
    monkeypatch.setenv("OPEN_MECHANIC_LOCAL_MODEL", "qwen-test")

    with pytest.raises(ValueError, match="http:// or https://"):
        DiagnosticEngine(provider="local")


def test_local_rejects_credentials_in_url(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPEN_MECHANIC_LOCAL_URL", "http://user:secret@127.0.0.1:8080/v1")
    monkeypatch.setenv("OPEN_MECHANIC_LOCAL_MODEL", "qwen-test")

    with pytest.raises(ValueError, match="OPEN_MECHANIC_LOCAL_API_KEY") as excinfo:
        DiagnosticEngine(provider="local")
    assert "secret" not in str(excinfo.value)


def test_local_opener_refuses_redirects() -> None:
    handlers = [
        h for h in diagnose._LOCAL_OPENER.handlers if isinstance(h, diagnose._NoRedirectHandler)
    ]
    assert len(handlers) == 1
    request = urllib.request.Request("http://127.0.0.1:8080/v1/chat/completions", method="POST")
    assert (
        handlers[0].redirect_request(
            request, io.BytesIO(), 302, "Found", http.client.HTTPMessage(), "http://evil/x"
        )
        is None
    )


def test_local_requires_model(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPEN_MECHANIC_LOCAL_URL", "http://127.0.0.1:8080/v1")

    with pytest.raises(ValueError, match="OPEN_MECHANIC_LOCAL_MODEL"):
        DiagnosticEngine(provider="local")


def test_local_model_argument_overrides_env(monkeypatch: pytest.MonkeyPatch) -> None:
    _local_env(monkeypatch)

    engine = DiagnosticEngine(model="other-model", provider="local")

    assert engine._model == "other-model"


def test_local_model_argument_satisfies_missing_env_model(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OPEN_MECHANIC_LOCAL_URL", "http://127.0.0.1:8080/v1")

    engine = DiagnosticEngine(model="arg-model", provider="local")

    assert engine._model == "arg-model"


@pytest.mark.parametrize("value", ["abc", "0", "-5", "nan", "inf"])
def test_local_rejects_bad_timeout(monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    _local_env(monkeypatch)
    monkeypatch.setenv("OPEN_MECHANIC_LOCAL_TIMEOUT", value)

    with pytest.raises(ValueError, match="OPEN_MECHANIC_LOCAL_TIMEOUT"):
        DiagnosticEngine()


@pytest.mark.parametrize(("value", "expected"), [(None, 120.0), ("  ", 120.0), ("7.5", 7.5)])
def test_local_timeout_values(
    monkeypatch: pytest.MonkeyPatch, value: str | None, expected: float
) -> None:
    _local_env(monkeypatch)
    if value is not None:
        monkeypatch.setenv("OPEN_MECHANIC_LOCAL_TIMEOUT", value)

    engine = DiagnosticEngine()

    assert engine._local_timeout == expected


def test_destination_labels(monkeypatch: pytest.MonkeyPatch) -> None:
    anthropic_engine = DiagnosticEngine(api_key="test-key", model="claude-test")
    _local_env(monkeypatch)
    local_engine = DiagnosticEngine()

    assert anthropic_engine.destination == "Anthropic (claude-test)"
    assert local_engine.destination == "local server http://127.0.0.1:8080/v1 (qwen-test)"


def test_local_response_schema_strips_keywords_and_closes_objects() -> None:
    raw = DiagnosisAIOutput.model_json_schema()
    assert '"minimum"' in json.dumps(raw)

    cleaned = local_response_schema(raw)

    dumped = json.dumps(cleaned)
    for key in (
        "minimum",
        "maximum",
        "exclusiveMinimum",
        "exclusiveMaximum",
        "multipleOf",
        "minLength",
        "maxLength",
    ):
        assert f'"{key}"' not in dumped
    assert cleaned["additionalProperties"] is False
    assert cleaned["$defs"]["EstimatedCostUsd"]["additionalProperties"] is False
    assert cleaned["properties"]["summary"] == raw["properties"]["summary"]
    assert raw["$defs"]["EstimatedCostUsd"].get("additionalProperties") is None


def test_local_response_schema_handles_nested_lists_and_scalars() -> None:
    schema = {
        "type": "object",
        "properties": {
            "name": {"type": "string", "minLength": 1, "maxLength": 9},
            "count": {"type": "integer", "minimum": 0, "multipleOf": 2},
            "either": {
                "anyOf": [
                    {"type": "number", "exclusiveMinimum": 0, "exclusiveMaximum": 10},
                    {"type": "object", "properties": {}},
                ]
            },
        },
    }

    assert local_response_schema(schema) == {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "name": {"type": "string"},
            "count": {"type": "integer"},
            "either": {
                "anyOf": [
                    {"type": "number"},
                    {"type": "object", "properties": {}, "additionalProperties": False},
                ]
            },
        },
    }


def test_local_call_posts_chat_completion_and_maps_result(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _local_env(monkeypatch)
    monkeypatch.setenv("OPEN_MECHANIC_LOCAL_API_KEY", "secret-token")
    monkeypatch.setenv("OPEN_MECHANIC_LOCAL_TIMEOUT", "30")
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    fake = _patch_urlopen(monkeypatch, [_good_reply("from local")])
    engine = DiagnosticEngine()

    result = engine.diagnose(_vehicle(), _dtcs(), {})

    assert result.summary == "from local"
    assert result.severity == "warning"
    assert result.estimated_cost_usd == {"low": 100, "high": 500}
    assert result.disclaimer == DISCLAIMER
    assert result.cached is False
    assert len(fake.requests) == 1
    request = fake.requests[0]
    assert request.full_url == "http://127.0.0.1:8080/v1/chat/completions"
    assert request.get_method() == "POST"
    assert request.get_header("Content-type") == "application/json"
    assert request.get_header("Authorization") == "Bearer secret-token"
    assert fake.timeouts == [30.0]
    assert request.data is not None
    body: dict[str, Any] = json.loads(request.data)
    assert body["model"] == "qwen-test"
    assert body["max_tokens"] == diagnose.LOCAL_MAX_TOKENS
    assert body["messages"] == [
        {"role": "system", "content": DIAGNOSTIC_SYSTEM_PROMPT},
        {"role": "user", "content": format_diagnostic_prompt(_vehicle(), _dtcs(), {})},
    ]
    response_format = body["response_format"]
    assert response_format["type"] == "json_schema"
    assert response_format["json_schema"]["name"] == "diagnosis"
    assert response_format["json_schema"]["strict"] is True
    assert response_format["json_schema"]["schema"] == local_response_schema(
        DiagnosisAIOutput.model_json_schema()
    )


def test_local_call_omits_authorization_without_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    _local_env(monkeypatch)
    monkeypatch.setenv("OPEN_MECHANIC_LOCAL_API_KEY", "")
    fake = _patch_urlopen(monkeypatch, [_good_reply("no key")])
    engine = DiagnosticEngine()

    result = engine.diagnose(_vehicle(), _dtcs(), {})

    assert result.summary == "no key"
    assert not fake.requests[0].has_header("Authorization")
    assert fake.timeouts == [120.0]


def test_local_result_is_cached(monkeypatch: pytest.MonkeyPatch) -> None:
    _local_env(monkeypatch)
    fake = _patch_urlopen(monkeypatch, [_good_reply("first"), _good_reply("second")])
    engine = DiagnosticEngine()

    first = engine.diagnose(_vehicle(), _dtcs(), {})
    second = engine.diagnose(_vehicle(), _dtcs(), {})

    assert first.cached is False
    assert second.cached is True
    assert second.summary == "first"
    assert len(fake.requests) == 1


@pytest.mark.parametrize(
    "error",
    [
        urllib.error.URLError("connection refused"),
        urllib.error.HTTPError("http://x", 500, "boom", {}, None),  # type: ignore[arg-type]
        TimeoutError("timed out"),
        ConnectionResetError("reset"),
        http.client.IncompleteRead(b"partial"),
        ValueError("Invalid header value"),
    ],
)
def test_local_connection_failures_raise_diagnostic_error(
    monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    _local_env(monkeypatch)
    _patch_urlopen(monkeypatch, [error])
    engine = DiagnosticEngine()

    with pytest.raises(DiagnosticError, match="http://127.0.0.1:8080/v1/chat/completions"):
        engine.diagnose(_vehicle(), _dtcs(), {})


@pytest.mark.parametrize(
    "reply",
    [
        b"not json",
        b"{}",
        b'{"choices": []}',
        b'{"choices": null}',
        b'{"choices": [{}]}',
        b'{"choices": [{"message": {}}]}',
        _chat_reply(None),
        _chat_reply("not json at all"),
        _chat_reply('{"severity": "unknown"}'),
    ],
)
def test_local_bad_replies_give_uncached_fallback(
    monkeypatch: pytest.MonkeyPatch, reply: bytes
) -> None:
    _local_env(monkeypatch)
    fake = _patch_urlopen(monkeypatch, [reply, _good_reply("recovered")])
    engine = DiagnosticEngine()

    first = engine.diagnose(_vehicle(), _dtcs(), {})
    second = engine.diagnose(_vehicle(), _dtcs(), {})

    assert first.summary == FALLBACK_SUMMARY
    assert first.disclaimer == DISCLAIMER
    assert second.summary == "recovered"
    assert second.cached is False
    assert len(fake.requests) == 2


def test_cache_key_differs_by_provider_and_model(monkeypatch: pytest.MonkeyPatch) -> None:
    anthropic_engine = DiagnosticEngine(api_key="test-key", model="shared-model")
    other_anthropic_engine = DiagnosticEngine(api_key="test-key", model="other-model")
    _local_env(monkeypatch)
    local_engine = DiagnosticEngine(model="shared-model")
    other_local_engine = DiagnosticEngine(model="other-model")

    keys = {
        engine._diagnostic_cache_key(["P0420"], "2018 Ford F-150", {})
        for engine in (
            anthropic_engine,
            other_anthropic_engine,
            local_engine,
            other_local_engine,
        )
    }

    assert len(keys) == 4
