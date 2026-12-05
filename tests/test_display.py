from __future__ import annotations

from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
from rich.console import Console
from rich.panel import Panel

from open_mechanic.ai.diagnose import DISCLAIMER, DiagnosisResult
from open_mechanic.display import (
    SEVERITY_STYLES,
    diagnosis_markdown,
    render_diagnosis,
    save_diagnosis_markdown,
    severity_style,
)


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


def test_diagnosis_markdown_has_every_section() -> None:
    markdown = diagnosis_markdown(_result(dtc_codes=["P0420", "P0301"]), "2018 Ford F-150")

    assert markdown == "\n".join(
        [
            "# Diagnosis: 2018 Ford F-150",
            "",
            "Date: 2026-05-22 01:02",
            "",
            "Severity: CRITICAL",
            "",
            "Fault codes: P0420, P0301",
            "",
            "## Summary",
            "",
            "Catalyst efficiency is low",
            "",
            "## Likely causes",
            "",
            "- Failing catalytic converter",
            "- Exhaust leak",
            "",
            "## Repair steps",
            "",
            "1. Inspect the exhaust",
            "2. Replace the converter",
            "",
            "## Details",
            "",
            "- Estimated cost: $100 – $1,500",
            "- DIY: No (hard)",
            "- Urgency: Soon",
            "",
            f"> ⚠ {DISCLAIMER}",
        ]
    )


@pytest.mark.parametrize(
    ("severity", "label"),
    [
        ("info", "INFO"),
        ("warning", "WARNING"),
        ("critical", "CRITICAL"),
        ("do_not_drive", "DO NOT DRIVE"),
        ("Unheard_Of", "UNHEARD_OF"),
    ],
)
def test_diagnosis_markdown_severity_label_has_no_symbol(severity: str, label: str) -> None:
    markdown = diagnosis_markdown(_result(severity=severity), "2018 Ford F-150")

    assert f"\nSeverity: {label}\n" in markdown


def test_diagnosis_markdown_leaves_out_empty_sections() -> None:
    markdown = diagnosis_markdown(_result(likely_causes=[], repair_steps=[]), "2018 Ford F-150")

    assert "## Summary" in markdown
    assert "## Likely causes" not in markdown
    assert "## Repair steps" not in markdown
    assert "## Details" in markdown


def test_diagnosis_markdown_keeps_one_empty_section_only() -> None:
    markdown = diagnosis_markdown(_result(likely_causes=[]), "2018 Ford F-150")

    assert "## Likely causes" not in markdown
    assert "1. Inspect the exhaust" in markdown

    markdown = diagnosis_markdown(_result(repair_steps=[]), "2018 Ford F-150")

    assert "## Repair steps" not in markdown
    assert "- Failing catalytic converter" in markdown


def test_diagnosis_markdown_reports_unknown_cost_and_diy_yes() -> None:
    result = _result(estimated_cost_usd={"low": 0, "high": 0}, diy_feasible=True)

    markdown = diagnosis_markdown(result, "2018 Ford F-150")

    assert "- Estimated cost: unknown" in markdown
    assert "- DIY: Yes (hard)" in markdown


def test_diagnosis_markdown_prints_cost_when_only_one_end_is_set() -> None:
    markdown = diagnosis_markdown(_result(estimated_cost_usd={"high": 900}), "2018 Ford F-150")

    assert "- Estimated cost: $0 – $900" in markdown


def test_diagnosis_markdown_without_codes_says_none() -> None:
    markdown = diagnosis_markdown(_result(dtc_codes=[]), "2018 Ford F-150")

    assert "\nFault codes: none\n" in markdown


def test_diagnosis_markdown_keeps_model_text_as_plain_text() -> None:
    result = _result(summary="Code [P0420] *seen*", urgency="now [x]")

    markdown = diagnosis_markdown(result, "2018 Ford F-150 (mileage unknown)")

    assert markdown.startswith("# Diagnosis: 2018 Ford F-150 (mileage unknown)\n")
    assert "Code [P0420] *seen*" in markdown
    assert "- Urgency: Now [x]" in markdown


def test_save_diagnosis_markdown_writes_named_file(tmp_path: Path) -> None:
    directory = tmp_path / "nested" / "diagnoses"
    result = _result(dtc_codes=["P0420", "P0301"])

    path = save_diagnosis_markdown(result, "2018 Ford F-150", directory)

    assert path == directory / "20260522-010203-P0420-P0301.md"
    content = path.read_text(encoding="utf-8")
    assert content == diagnosis_markdown(result, "2018 Ford F-150") + "\n"
    assert content.endswith(f"> ⚠ {DISCLAIMER}\n")


def test_save_diagnosis_markdown_names_empty_codes(tmp_path: Path) -> None:
    path = save_diagnosis_markdown(_result(dtc_codes=[]), "2018 Ford F-150", tmp_path)

    assert path.name == "20260522-010203-no-codes.md"


def test_save_diagnosis_markdown_keeps_only_safe_name_characters(tmp_path: Path) -> None:
    path = save_diagnosis_markdown(
        _result(dtc_codes=["P04/20", "../x y"]), "2018 Ford F-150", tmp_path
    )

    assert path == tmp_path / "20260522-010203-P0420-xy.md"
    assert path.parent == tmp_path


def test_save_diagnosis_markdown_with_only_unsafe_codes_uses_no_codes(tmp_path: Path) -> None:
    path = save_diagnosis_markdown(_result(dtc_codes=["/ /"]), "2018 Ford F-150", tmp_path)

    assert path.name == "20260522-010203-no-codes.md"


def test_save_diagnosis_markdown_never_overwrites(tmp_path: Path) -> None:
    first = save_diagnosis_markdown(_result(), "2018 Ford F-150", tmp_path)
    second = save_diagnosis_markdown(_result(summary="Second"), "2018 Ford F-150", tmp_path)
    third = save_diagnosis_markdown(_result(summary="Third"), "2018 Ford F-150", tmp_path)

    assert [first.name, second.name, third.name] == [
        "20260522-010203-P0420.md",
        "20260522-010203-P0420-2.md",
        "20260522-010203-P0420-3.md",
    ]
    assert "Catalyst efficiency is low" in first.read_text(encoding="utf-8")
    assert "Second" in second.read_text(encoding="utf-8")
    assert "Third" in third.read_text(encoding="utf-8")


def test_save_diagnosis_markdown_caps_codes_in_the_name(tmp_path: Path) -> None:
    result = _result(dtc_codes=["P0300", "P0301", "P0302", "P0303", "P0304"])

    path = save_diagnosis_markdown(result, "2018 Ford F-150", tmp_path)

    assert path.name == "20260522-010203-P0300-P0301-P0302-and-2-more.md"


def test_diagnosis_markdown_keeps_model_text_on_one_line() -> None:
    result = _result(
        summary="Low\n## injected heading",
        likely_causes=["cause\n> fake quote"],
        repair_steps=["step one\n\nstep two"],
    )

    markdown = diagnosis_markdown(result, "2018 Ford F-150")

    assert "Low ## injected heading" in markdown
    assert "- cause > fake quote" in markdown
    assert "1. step one step two" in markdown
    assert "\n## injected heading" not in markdown
    assert markdown.endswith(f"> ⚠ {DISCLAIMER}")
