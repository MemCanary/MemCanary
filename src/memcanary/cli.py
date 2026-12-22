"""Command-line interface."""

import typer

from memcanary import __version__

app = typer.Typer(no_args_is_help=True, add_completion=False)


@app.callback()
def main() -> None:
    """Test whether one principal's agent memory can leak to another."""


@app.command("version")
def version_command() -> None:
    """Print the installed MemCanary version."""
    typer.echo(__version__)
