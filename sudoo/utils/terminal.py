"""Rich-based terminal UI utilities."""

from rich.console import Console
from rich.progress import BarColumn, Progress, SpinnerColumn, TextColumn, TimeElapsedColumn
from rich.prompt import Confirm, Prompt
from rich.table import Table

# Global console instance
console = Console()


def error(message: str) -> None:
    """Print an error message."""
    console.print(f"[bold red]Error:[/bold red] {message}")


def warning(message: str) -> None:
    """Print a warning message."""
    console.print(f"[bold yellow]Warning:[/bold yellow] {message}")


def success(message: str) -> None:
    """Print a success message."""
    console.print(f"[bold green]Success:[/bold green] {message}")


def info(message: str) -> None:
    """Print an info message."""
    console.print(f"[bold blue]Info:[/bold blue] {message}")


def dim(message: str) -> None:
    """Print a dimmed message."""
    console.print(f"[dim]{message}[/dim]")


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
        f"[bold yellow][unstable][/bold yellow] {feature} uses undocumented APIs and may break without notice."
    )
