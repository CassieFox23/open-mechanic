"""Rich output helpers shared by the CLI tools and the diagnosis script."""

from __future__ import annotations

# pyright: reportMissingTypeStubs=false
import re
from pathlib import Path

from rich.console import Console
from rich.markup import escape
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from open_mechanic.ai.diagnose import DiagnosisResult

SEVERITY_STYLES: dict[str, tuple[str, str]] = {
    "info": ("dim white", "ℹ INFO"),
    "warning": ("yellow", "⚠ WARNING"),
    "critical": ("red", "✗ CRITICAL"),
    "do_not_drive": ("bold red", "✗ DO NOT DRIVE"),
}


def severity_style(severity: str) -> tuple[str, str]:
    """Return the rich style and display label for a severity string.

    Unknown severities fall back to a yellow label made from the upper-cased value.
    """
    key = severity.lower()
    return SEVERITY_STYLES.get(key, ("yellow", f"⚠ {key.upper()}"))


def render_diagnosis(console: Console, result: DiagnosisResult, vehicle_label: str) -> None:
    """Print a formatted AI diagnosis.

    Args:
        console: The rich console to print to.
        result: The diagnosis returned by the engine.
        vehicle_label: Vehicle description for the header, built by the caller.
    """
    border_style, severity_label = severity_style(result.severity)

    if "red" in border_style:
        panel_border = "red"
    elif "yellow" in border_style:
        panel_border = "yellow"
    else:
        panel_border = "dim"

    header = Text()
    _ = header.append(f"Diagnosis: {vehicle_label}\n", style="bold white")
    _ = header.append("Severity: ", style="bold")
    _ = header.append(severity_label, style=border_style)
    console.print(Panel(header, border_style=panel_border, padding=(0, 2)))
    console.print()

    console.print("[bold]Summary[/bold]")
    console.print(f"  {escape(result.summary)}")
    console.print()

    if result.likely_causes:
        console.print("[bold]Likely Causes[/bold]")
        for i, cause in enumerate(result.likely_causes, 1):
            console.print(f"  {i}. {escape(cause)}")
        console.print()

    if result.repair_steps:
        console.print("[bold]Repair Steps[/bold]")
        for i, step in enumerate(result.repair_steps, 1):
            console.print(f"  {i}. {escape(step)}")
        console.print()

    details = Table(show_header=False, box=None, padding=(0, 2))
    details.add_column("Key", style="bold dim", no_wrap=True, width=18)
    details.add_column("Value")

    low = result.estimated_cost_usd.get("low", 0)
    high = result.estimated_cost_usd.get("high", 0)
    diy_label = "Yes" if result.diy_feasible else "No"

    cost_text = "unknown" if low == 0 and high == 0 else f"${low:,} – ${high:,}"
    details.add_row("Estimated Cost", cost_text)
    details.add_row("DIY Feasible", f"{diy_label}  [dim]({escape(result.diy_difficulty)})[/dim]")
    details.add_row("Urgency", escape(result.urgency.capitalize()))

    console.print(details)
    console.print()
    console.print(f"[yellow dim]⚠ {escape(result.disclaimer)}[/yellow dim]")


MARKDOWN_NAME_CODES = 3


def _one_line(text: str) -> str:
    return " ".join(text.split())


def diagnosis_markdown(result: DiagnosisResult, vehicle_label: str) -> str:
    """Return a diagnosis as a markdown document, without a trailing newline.

    Args:
        result: The diagnosis returned by the engine.
        vehicle_label: Vehicle description for the title, built by the caller.
    """
    severity_label = severity_style(result.severity)[1].partition(" ")[2]
    codes_text = ", ".join(result.dtc_codes) or "none"

    low = result.estimated_cost_usd.get("low", 0)
    high = result.estimated_cost_usd.get("high", 0)
    cost_text = f"${low:,} – ${high:,}" if low or high else "unknown"
    diy_label = "Yes" if result.diy_feasible else "No"

    lines = [
        f"# Diagnosis: {vehicle_label}",
        "",
        f"Date: {result.timestamp:%Y-%m-%d %H:%M}",
        "",
        f"Severity: {severity_label}",
        "",
        f"Fault codes: {codes_text}",
        "",
        "## Summary",
        "",
        _one_line(result.summary),
        "",
    ]

    if result.likely_causes:
        lines.extend(["## Likely causes", ""])
        lines.extend(f"- {_one_line(cause)}" for cause in result.likely_causes)
        lines.append("")

    if result.repair_steps:
        lines.extend(["## Repair steps", ""])
        lines.extend(f"{i}. {_one_line(step)}" for i, step in enumerate(result.repair_steps, 1))
        lines.append("")

    lines.extend(
        [
            "## Details",
            "",
            f"- Estimated cost: {cost_text}",
            f"- DIY: {diy_label} ({result.diy_difficulty})",
            f"- Urgency: {result.urgency.capitalize()}",
            "",
            f"> ⚠ {result.disclaimer}",
        ]
    )
    return "\n".join(lines)


def save_diagnosis_markdown(result: DiagnosisResult, vehicle_label: str, directory: Path) -> Path:
    """Write a diagnosis as a markdown file in a directory and return its path.

    The file is named from the result's timestamp and fault codes. An existing file is
    never overwritten: a counter suffix (-2, -3, ...) is added to the name instead.

    Args:
        result: The diagnosis returned by the engine.
        vehicle_label: Vehicle description for the title, built by the caller.
        directory: Folder to save into. It is created, with parents, when missing.
    """
    directory.mkdir(parents=True, exist_ok=True)
    shown = result.dtc_codes[:MARKDOWN_NAME_CODES]
    extra = len(result.dtc_codes) - len(shown)
    codes = re.sub(r"[^A-Za-z0-9-]", "", "-".join(shown)) or "no-codes"
    if extra > 0:
        codes = f"{codes}-and-{extra}-more"
    stem = f"{result.timestamp:%Y%m%d-%H%M%S}-{codes}"
    text = diagnosis_markdown(result, vehicle_label) + "\n"

    path = directory / f"{stem}.md"
    counter = 2
    while True:
        try:
            with path.open("x", encoding="utf-8") as handle:
                _ = handle.write(text)
        except FileExistsError:
            path = directory / f"{stem}-{counter}.md"
            counter += 1
        else:
            return path
