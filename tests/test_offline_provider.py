from __future__ import annotations

import pytest

from open_mechanic.ai import diagnose
from open_mechanic.ai.diagnose import DISCLAIMER, DiagnosticEngine
from open_mechanic.db.models import VehicleProfile
from open_mechanic.dtc import DTCCode

VEHICLE_STR = "2018 Ford F-150 (85,000 miles)"
SUFFIX = "Basic rules only, no AI was used."


def _vehicle() -> VehicleProfile:
    return VehicleProfile(year=2018, make="Ford", model="F-150", mileage=85000, vin=None)


def _code(code: str, description: str, severity: str) -> DTCCode:
    return DTCCode(
        code=code,
        description=description,
        status="confirmed",
        severity=severity,
        category="powertrain",
    )


def _offline_engine(monkeypatch: pytest.MonkeyPatch) -> DiagnosticEngine:
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    return DiagnosticEngine()


def test_no_env_and_no_key_resolves_to_offline(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)

    engine = DiagnosticEngine()

    assert engine.provider == "offline"
    assert engine._client is None


def test_blank_key_in_env_counts_as_no_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "   ")

    assert DiagnosticEngine().provider == "offline"


def test_key_argument_without_provider_resolves_to_anthropic(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)

    engine = DiagnosticEngine(api_key="test-key")

    assert engine.provider == "anthropic"


def test_key_in_env_without_provider_resolves_to_anthropic(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")

    assert DiagnosticEngine().provider == "anthropic"


def test_explicit_offline_wins_over_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")

    by_argument = DiagnosticEngine(provider="offline")
    monkeypatch.setenv("OPEN_MECHANIC_AI_PROVIDER", " Offline ")
    by_env = DiagnosticEngine()

    assert by_argument.provider == "offline"
    assert by_env.provider == "offline"
    assert by_env._client is None


def test_explicit_anthropic_without_key_still_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setenv("OPEN_MECHANIC_AI_PROVIDER", "anthropic")

    with pytest.raises(ValueError, match="ANTHROPIC_API_KEY"):
        DiagnosticEngine()


def test_unknown_provider_error_lists_offline(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)

    with pytest.raises(ValueError, match="anthropic, local, offline"):
        DiagnosticEngine(provider="openai")


def test_offline_properties(monkeypatch: pytest.MonkeyPatch) -> None:
    offline = _offline_engine(monkeypatch)
    anthropic_engine = DiagnosticEngine(api_key="test-key", model="claude-test")
    monkeypatch.setenv("OPEN_MECHANIC_LOCAL_URL", "http://127.0.0.1:8080/v1")
    monkeypatch.setenv("OPEN_MECHANIC_LOCAL_MODEL", "qwen-test")
    local = DiagnosticEngine(provider="local")

    assert offline.destination == "offline rules on this machine (no AI)"
    assert offline.sends_data is False
    assert anthropic_engine.provider == "anthropic"
    assert anthropic_engine.sends_data is True
    assert local.provider == "local"
    assert local.sends_data is True


def test_offline_diagnosis_with_codes_uses_database_fields(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = _offline_engine(monkeypatch)
    dtcs = [
        _code("P0420", "Catalyst system efficiency below threshold", "warning"),
        _code("P0301", "Cylinder 1 misfire detected", "critical"),
    ]

    result = engine.diagnose(_vehicle(), dtcs, {})

    assert result.severity == "critical"
    assert result.urgency == "immediate"
    assert result.summary == f"2 fault codes from the offline database: P0420, P0301. {SUFFIX}"
    assert result.likely_causes == [
        "P0420: Catalyst system efficiency below threshold",
        "P0301: Cylinder 1 misfire detected",
    ]
    assert result.repair_steps == [
        "Look up each code's common causes for your vehicle in its service manual or a repair database.",
        "Check for other codes and recent repairs; fix the first code that set before the others.",
        "Have a qualified mechanic confirm the cause before replacing parts.",
    ]
    assert result.estimated_cost_usd == {"low": 0, "high": 0}
    assert result.diy_feasible is False
    assert result.diy_difficulty == "moderate"
    assert result.disclaimer == DISCLAIMER
    assert result.dtc_codes == ["P0420", "P0301"]
    assert result.vehicle_str == VEHICLE_STR
    assert result.cached is False


@pytest.mark.parametrize(
    ("severities", "severity", "urgency"),
    [
        (["info"], "info", "monitor"),
        (["info", "warning"], "warning", "soon"),
        (["warning", "info", "critical"], "critical", "immediate"),
        (["unknown"], "warning", "soon"),
        (["info", "unknown"], "warning", "soon"),
        (["unknown", "critical"], "critical", "immediate"),
        (["do_not_drive"], "warning", "soon"),
    ],
)
def test_offline_severity_ordering(
    monkeypatch: pytest.MonkeyPatch, severities: list[str], severity: str, urgency: str
) -> None:
    engine = _offline_engine(monkeypatch)
    dtcs = [_code(f"P{index:04d}", "Some fault", value) for index, value in enumerate(severities)]

    result = engine.diagnose(_vehicle(), dtcs, {})

    assert result.severity == severity
    assert result.urgency == urgency


def test_offline_diagnosis_with_no_codes(monkeypatch: pytest.MonkeyPatch) -> None:
    engine = _offline_engine(monkeypatch)

    result = engine.diagnose(_vehicle(), [], {})

    assert result.severity == "info"
    assert result.urgency == "monitor"
    assert result.summary == f"No fault codes reported. {SUFFIX}"
    assert result.likely_causes == []
    assert result.repair_steps == ["No action needed unless the car shows symptoms."]
    assert result.dtc_codes == []
    assert result.disclaimer == DISCLAIMER


def test_offline_builds_no_client_makes_no_prompt_and_caches_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def refuse(*args: object, **kwargs: object) -> object:
        raise AssertionError("offline provider must not send or prompt")

    monkeypatch.setattr(diagnose, "_LOCAL_OPENER", None)
    monkeypatch.setattr(diagnose, "format_diagnostic_prompt", refuse)
    monkeypatch.setattr(diagnose.anthropic, "Anthropic", refuse)
    engine = _offline_engine(monkeypatch)
    dtcs = [_code("P0420", "Catalyst system efficiency below threshold", "warning")]

    first = engine.diagnose(_vehicle(), dtcs, {})
    second = engine.diagnose(_vehicle(), dtcs, {}, bypass_cache=True)

    assert engine._client is None
    assert engine._cache == {}
    assert first.cached is False
    assert second.cached is False


def test_offline_summary_uses_singular_for_one_code(monkeypatch: pytest.MonkeyPatch) -> None:
    engine = _offline_engine(monkeypatch)

    result = engine.diagnose(_vehicle(), [_code("P0420", "Catalyst", "warning")], {})

    assert result.summary == f"1 fault code from the offline database: P0420. {SUFFIX}"
