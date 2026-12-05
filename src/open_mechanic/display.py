"""Rich output helpers shared by the CLI tools and the diagnosis script."""

from __future__ import annotations

# pyright: reportMissingTypeStubs=false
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
