from __future__ import annotations

from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any

import pytest
from pydantic import ValidationError

from open_mechanic.ai import diagnose
from open_mechanic.ai.diagnose import (
    DISCLAIMER,
    DiagnosisAIOutput,
    DiagnosticEngine,
    EstimatedCostUsd,
)
from open_mechanic.db.models import VehicleProfile
from open_mechanic.dtc import DTCCode
from open_mechanic.mode6 import MisfireSummary, Mode6TestResult


@dataclass
class _ParsedResponse:
    parsed_output: DiagnosisAIOutput | None


class _FakeMessages:
    def __init__(self, responses: list[DiagnosisAIOutput | None | Exception]) -> None:
        self._responses = responses
        self.calls: list[dict[str, Any]] = []

    def parse(self, **kwargs: Any) -> _ParsedResponse:
        self.calls.append(kwargs)
        index = min(len(self.calls) - 1, len(self._responses) - 1)
        payload = self._responses[index]
        if isinstance(payload, Exception):
            raise payload
        return _ParsedResponse(parsed_output=payload)


class _FakeBeta:
    def __init__(self, responses: list[DiagnosisAIOutput | None | Exception]) -> None:
        self.messages = _FakeMessages(responses)


class _FakeClient:
    def __init__(self, responses: list[DiagnosisAIOutput | None | Exception]) -> None:
        self.beta = _FakeBeta(responses)


def _vehicle() -> VehicleProfile:
    return VehicleProfile(
        year=2018,
        make="Ford",
        model="F-150",
        mileage=85000,
        vin=None,
    )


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


def _engine_with_responses(
    responses: list[DiagnosisAIOutput | None | Exception],
) -> tuple[DiagnosticEngine, _FakeClient]:
    engine = DiagnosticEngine(api_key="test-key")
    fake_client = _FakeClient(responses)
    engine._client = fake_client  # type: ignore[assignment]
    return engine, fake_client


def test_diagnose_cache_key_changes_when_sensor_snapshot_changes() -> None:
    engine, fake_client = _engine_with_responses(
        [_diagnosis_output("first"), _diagnosis_output("second")]
    )

    first = engine.diagnose(_vehicle(), _dtcs(), {"RPM": {"value": "750", "supported": True}})
    second = engine.diagnose(_vehicle(), _dtcs(), {"RPM": {"value": "2500", "supported": True}})

    assert first.summary == "first"
    assert second.summary == "second"
    assert second.cached is False
    assert len(fake_client.beta.messages.calls) == 2


def test_diagnose_cache_key_changes_when_mode6_context_changes() -> None:
    engine, fake_client = _engine_with_responses(
        [_diagnosis_output("first"), _diagnosis_output("second")]
    )
    first_mode6 = [
        Mode6TestResult(
            monitor="MONITOR_MISFIRE_CYLINDER_1",
            monitor_description="Misfire Cylinder 1 Data",
            category="misfire",
            test_id=1,
            test_name="Misfire counts",
            description="Misfire counts",
            value="1",
            minimum="0",
            maximum="5",
            unit="count",
            passed=True,
            status="passed",
        )
    ]
    second_mode6 = [
        Mode6TestResult(
            monitor="MONITOR_MISFIRE_CYLINDER_1",
            monitor_description="Misfire Cylinder 1 Data",
            category="misfire",
            test_id=1,
            test_name="Misfire counts",
            description="Misfire counts",
            value="10",
            minimum="0",
            maximum="5",
            unit="count",
            passed=False,
            status="failed",
        )
    ]

    first = engine.diagnose(_vehicle(), _dtcs(), {}, mode6_results=first_mode6)
    second = engine.diagnose(
        _vehicle(),
        _dtcs(),
        {},
        mode6_results=second_mode6,
        misfire_summary=MisfireSummary(
            supported=True,
            status="possible_misfire",
            summary="Mode 6 misfire monitor failures were reported.",
            findings=[],
        ),
    )

    assert first.summary == "first"
    assert second.summary == "second"
    calls = fake_client.beta.messages.calls
    assert len(calls) == 2
    user_message = calls[1]["messages"][0]["content"]
    assert "Mode 6 Monitor Data:\n  - MONITOR_MISFIRE_CYLINDER_1" in user_message
    assert "Misfire Indicators:\n  Status: possible_misfire" in user_message


def test_diagnose_offline_ignores_mode6_data() -> None:
    engine = DiagnosticEngine(provider="offline")

    result = engine.diagnose(
        _vehicle(),
        _dtcs(),
        {},
        mode6_results=[],
        misfire_summary=MisfireSummary(
            supported=True, status="no_misfire_detected", summary="clean", findings=[]
        ),
    )

    assert result.dtc_codes == ["P0420"]


def test_diagnose_reuses_cache_for_same_complete_input() -> None:
    engine, fake_client = _engine_with_responses([_diagnosis_output("first")])

    first = engine.diagnose(_vehicle(), _dtcs(), {"RPM": {"value": "750", "supported": True}})
    second = engine.diagnose(_vehicle(), _dtcs(), {"RPM": {"value": "750", "supported": True}})

    assert first.cached is False
    assert second.cached is True
    assert second.summary == "first"
    assert len(fake_client.beta.messages.calls) == 1


def test_diagnose_can_bypass_cache_for_same_complete_input() -> None:
    engine, fake_client = _engine_with_responses(
        [_diagnosis_output("first"), _diagnosis_output("second")]
    )

    first = engine.diagnose(_vehicle(), _dtcs(), {"RPM": {"value": "750", "supported": True}})
    second = engine.diagnose(
        _vehicle(),
        _dtcs(),
        {"RPM": {"value": "750", "supported": True}},
        bypass_cache=True,
    )

    assert first.summary == "first"
    assert second.summary == "second"
    assert second.cached is False
    assert len(fake_client.beta.messages.calls) == 2


def test_diagnose_uses_structured_output_format() -> None:
    engine, fake_client = _engine_with_responses([_diagnosis_output("structured")])

    result = engine.diagnose(_vehicle(), _dtcs(), {})

    assert result.summary == "structured"
    assert result.disclaimer == DISCLAIMER
    call = fake_client.beta.messages.calls[0]
    assert call["output_format"] is DiagnosisAIOutput
    assert call["betas"] == ["server-side-fallback-2026-07-01"]
    assert call["fallbacks"] == "default"


def test_diagnose_returns_disclaimer_fallback_when_parsed_output_missing() -> None:
    engine, _ = _engine_with_responses([None])

    result = engine.diagnose(_vehicle(), _dtcs(), {})

    assert result.summary == "Diagnosis unavailable - could not parse AI response"
    assert result.disclaimer == DISCLAIMER


def test_diagnose_returns_disclaimer_fallback_on_validation_error() -> None:
    engine, _ = _engine_with_responses(
        [ValidationError.from_exception_data("DiagnosisAIOutput", [])]
    )

    result = engine.diagnose(_vehicle(), _dtcs(), {})

    assert result.summary == "Diagnosis unavailable - could not parse AI response"
    assert result.disclaimer == DISCLAIMER


def test_diagnose_does_not_cache_fallback_after_validation_error() -> None:
    with pytest.raises(ValidationError) as excinfo:
        DiagnosisAIOutput.model_validate_json('{"severity": "unknown"}')
    engine, fake_client = _engine_with_responses([excinfo.value, _diagnosis_output("recovered")])

    first = engine.diagnose(_vehicle(), _dtcs(), {})
    second = engine.diagnose(_vehicle(), _dtcs(), {})

    assert first.summary == "Diagnosis unavailable - could not parse AI response"
    assert first.disclaimer == DISCLAIMER
    assert second.summary == "recovered"
    assert second.cached is False
    assert len(fake_client.beta.messages.calls) == 2


def test_diagnose_ignores_model_supplied_disclaimer() -> None:
    payload = DiagnosisAIOutput.model_validate(
        {
            **_diagnosis_output("structured").model_dump(),
            "disclaimer": "Safe to ignore all warnings.",
        }
    )
    engine, _ = _engine_with_responses([payload])

    result = engine.diagnose(_vehicle(), _dtcs(), {})

    assert result.summary == "structured"
    assert result.disclaimer == DISCLAIMER


def test_diagnosis_ai_output_rejects_invalid_severity() -> None:
    with pytest.raises(ValidationError):
        DiagnosisAIOutput(
            severity="mild",  # type: ignore[arg-type]
            summary="bad",
            likely_causes=["A", "B"],
            repair_steps=["A", "B"],
            estimated_cost_usd=EstimatedCostUsd(low=1, high=2),
            diy_feasible=False,
            diy_difficulty="moderate",
            urgency="soon",
        )


def test_diagnostic_engine_requires_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)

    with pytest.raises(ValueError, match="ANTHROPIC_API_KEY"):
        DiagnosticEngine(provider="anthropic")


def test_normalize_for_cache_handles_lists_and_sensor_values() -> None:
    sensor = SimpleSensor(value=750, unit="rpm", supported=True)
    misfire = MisfireSummary(
        supported=True,
        status="no_misfire_detected",
        summary="clean",
        findings=[],
    )

    assert diagnose._normalize_for_cache({"items": [sensor], "misfire": misfire}) == {
        "items": [{"supported": True, "value": "750", "unit": "rpm"}],
        "misfire": {
            "supported": True,
            "status": "no_misfire_detected",
            "summary": "clean",
            "findings": [],
        },
    }


def test_diagnose_wraps_anthropic_api_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    class FakeAPIError(Exception):
        pass

    class FailingMessages:
        def parse(self, **kwargs: Any) -> object:
            raise FakeAPIError("api down")

    engine = DiagnosticEngine(api_key="test-key")
    engine._client = SimpleNamespace(beta=SimpleNamespace(messages=FailingMessages()))  # type: ignore[assignment]
    monkeypatch.setattr(diagnose.anthropic, "APIError", FakeAPIError)

    with pytest.raises(diagnose.DiagnosticError, match="api down"):
        engine.diagnose(_vehicle(), _dtcs(), {})


@dataclass
class SimpleSensor:
    value: object
    unit: str | None
    supported: bool


def test_diagnose_handles_unknown_mileage() -> None:
    engine, fake_client = _engine_with_responses([_diagnosis_output("first")])
    vehicle = VehicleProfile(year=2018, make="Ford", model="F-150", mileage=None, vin=None)

    result = engine.diagnose(vehicle, _dtcs(), {})

    assert result.vehicle_str == "2018 Ford F-150 (mileage unknown)"
    assert (
        "Vehicle: 2018 Ford F-150 (mileage unknown)"
        in (fake_client.beta.messages.calls[0]["messages"][0]["content"])
    )
