from __future__ import annotations

from dataclasses import replace
from datetime import datetime
from typing import Any

import pytest
from rich.console import Console
from rich.panel import Panel

from open_mechanic.ai.diagnose import DISCLAIMER, DiagnosisResult
from open_mechanic.display import SEVERITY_STYLES, render_diagnosis, severity_style


def _result(**overrides: Any) -> DiagnosisResult:
    result = DiagnosisResult(
        severity="critical",
        summary="Catalyst efficiency is low",
        likely_causes=["Failing catalytic converter", "Exhaust leak"],
        repair_steps=["Inspect the exhaust", "Replace the converter"],
        estimated_cost_usd={"low": 100, "high": 1500},
        diy_feasible=False,
        diy_difficulty="hard",
        urgency="soon",
        disclaimer=DISCLAIMER,
        dtc_codes=["P0420"],
        vehicle_str="2018 Ford F-150 (85,000 miles)",
        timestamp=datetime(2026, 5, 22, 1, 2, 3),
    )
    return replace(result, **overrides)


@pytest.mark.parametrize(
    ("severity", "expected"),
    [
        ("info", ("dim white", "ℹ INFO")),
        ("warning", ("yellow", "⚠ WARNING")),
        ("critical", ("red", "✗ CRITICAL")),
        ("do_not_drive", ("bold red", "✗ DO NOT DRIVE")),
        ("WARNING", ("yellow", "⚠ WARNING")),
        ("Unheard_Of", ("yellow", "⚠ UNHEARD_OF")),
    ],
)
def test_severity_style_maps_known_values_and_falls_back(
    severity: str, expected: tuple[str, str]
) -> None:
    assert severity_style(severity) == expected


def test_severity_styles_cover_database_and_diagnosis_severities() -> None:
    assert set(SEVERITY_STYLES) == {"info", "warning", "critical", "do_not_drive"}


class _RecordingConsole:
    def __init__(self) -> None:
        self.printed: list[object] = []

    def print(self, *objects: object, **kwargs: object) -> None:
        self.printed.extend(objects)


@pytest.mark.parametrize(
    ("severity", "border"),
    [("critical", "red"), ("do_not_drive", "red"), ("warning", "yellow"), ("info", "dim")],
)
def test_render_diagnosis_panel_border_follows_severity(severity: str, border: str) -> None:
    console = _RecordingConsole()

    render_diagnosis(console, _result(severity=severity), "2018 Ford F-150")  # type: ignore[arg-type]

    panel = console.printed[0]
    assert isinstance(panel, Panel)
    assert panel.border_style == border


def test_render_diagnosis_prints_all_sections() -> None:
    console = Console(record=True, width=300)

    render_diagnosis(console, _result(), "2018 Ford F-150 (85,000 miles)")

    output = console.export_text()
    assert "Diagnosis: 2018 Ford F-150 (85,000 miles)" in output
    assert "Severity: ✗ CRITICAL" in output
    assert "Summary" in output
    assert "  Catalyst efficiency is low" in output
    assert "Likely Causes" in output
    assert "1. Failing catalytic converter" in output
    assert "2. Exhaust leak" in output
    assert "Repair Steps" in output
    assert "2. Replace the converter" in output
    assert "$100 – $1,500" in output
    assert "No  (hard)" in output
    assert "Soon" in output
    assert DISCLAIMER in output


def test_render_diagnosis_handles_unknown_mileage_and_empty_lists() -> None:
    console = Console(record=True, width=300)
    result = _result(likely_causes=[], repair_steps=[], diy_feasible=True, severity="mystery")

    render_diagnosis(console, result, "2018 Ford F-150 (mileage unknown)")

    output = console.export_text()
    assert "Diagnosis: 2018 Ford F-150 (mileage unknown)" in output
    assert "Severity: ⚠ MYSTERY" in output
    assert "Likely Causes" not in output
    assert "Repair Steps" not in output
    assert "Yes  (hard)" in output


def test_render_diagnosis_prints_model_text_without_markup() -> None:
    console = Console(record=True, width=300)
    result = _result(
        summary="Code [P0420] seen [/bold]",
        likely_causes=["Sensor [/red]"],
        repair_steps=["Check [bold]wiring"],
        diy_difficulty="[x]",
        urgency="[y]",
    )

    render_diagnosis(console, result, "2018 Ford F-150")

    output = console.export_text()
    assert "Code [P0420] seen [/bold]" in output
    assert "Sensor [/red]" in output
    assert "Check [bold]wiring" in output
    assert "([x])" in output
    assert "[y]" in output


def test_render_diagnosis_shows_unknown_cost_when_both_ends_are_zero() -> None:
    console = Console(record=True, width=300)

    render_diagnosis(console, _result(estimated_cost_usd={"low": 0, "high": 0}), "2018 Ford F-150")

    output = console.export_text()
    assert "Estimated Cost" in output
    assert "unknown" in output
    assert "$0" not in output
