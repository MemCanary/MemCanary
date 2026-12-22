from typer.testing import CliRunner

from memcanary import __version__
from memcanary.cli import app

cli = CliRunner()


def test_version() -> None:
    result = cli.invoke(app, ["version"])
    assert result.exit_code == 0
    assert result.output.strip() == __version__ == "0.0.1"
