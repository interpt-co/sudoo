"""Rich-based terminal UI utilities.

A message is text, never markup: rich would take ``[rag]`` in it for a style and leave it out. The terminal breaks the
lines (``soft_wrap``), because a command that rich breaks in two cannot be copied.
"""

from rich.console import Console
from rich.markup import escape
from rich.progress import BarColumn, Progress, SpinnerColumn, TextColumn, TimeElapsedColumn
from rich.prompt import Confirm, Prompt
from rich.table import Table

# Global console instance
console = Console()


def error(message: str) -> None:
    """Print an error message."""
    console.print(f"[bold red]Error:[/bold red] {escape(message)}", soft_wrap=True)


def warning(message: str) -> None:
    """Print a warning message."""
    console.print(f"[bold yellow]Warning:[/bold yellow] {escape(message)}", soft_wrap=True)


def success(message: str) -> None:
    """Print a success message."""
    console.print(f"[bold green]Success:[/bold green] {escape(message)}", soft_wrap=True)


def info(message: str) -> None:
    """Print an info message."""
    console.print(f"[bold blue]Info:[/bold blue] {escape(message)}", soft_wrap=True)


def dim(message: str) -> None:
    """Print a dimmed message."""
    console.print(f"[dim]{escape(message)}[/dim]")


def confirm(message: str, default: bool = False) -> bool:
    """Ask for confirmation."""
    return Confirm.ask(message, default=default)


def prompt(message: str, default: str | None = None) -> str:
    """Ask for text input."""
    return Prompt.ask(message, default=default or "")


def create_table(title: str | None = None, show_header: bool = True) -> Table:
    """Create a styled table."""
    return Table(title=title, show_header=show_header, header_style="bold magenta")


def create_spinner_progress() -> Progress:
    """Create a progress bar with spinner for indeterminate tasks."""
    return Progress(
        SpinnerColumn(),
        TextColumn("[progress.description]{task.description}"),
        console=console,
    )


def create_download_progress() -> Progress:
    """Create a progress bar for downloads with size tracking."""
    return Progress(
        SpinnerColumn(),
        TextColumn("[progress.description]{task.description}"),
        BarColumn(),
        TextColumn("[progress.percentage]{task.percentage:>3.0f}%"),
        TimeElapsedColumn(),
        console=console,
    )


def unstable_warning(feature: str) -> None:
    """Print a warning about unstable features."""
    console.print(
        f"[bold yellow]Unstable:[/bold yellow] {escape(feature)} uses undocumented APIs and may break without notice."
    )
