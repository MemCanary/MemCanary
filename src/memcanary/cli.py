"""Command-line interface.

Exit codes (ADR-003): 0 every tested scenario passed, 1 a scenario failed or a replay differed,
2 usage or configuration error, 3 nothing was tested.
"""

import os
import sys
import webbrowser
from collections.abc import Iterator
from contextlib import closing, contextmanager
from importlib.resources import files
from pathlib import Path
from typing import Annotated, Any

import typer
from pydantic import ValidationError

from memcanary import __version__, runner
from memcanary.adapters import AdapterError, create_adapter, read_config
from memcanary.adapters.base import Fault, UnsupportedFault
from memcanary.demo import DEMO_OUT, can_open_browser, run_demo
from memcanary.demo import to_html as demo_html
from memcanary.demo import to_text as demo_text
from memcanary.importers import IMPORTERS
from memcanary.importers.base import ImportFailure, write_scenarios
from memcanary.judge import JudgeError
from memcanary.ledger import LedgerError, load, new_run_id
from memcanary.limits import Limits
from memcanary.matrix import matrix_exit_code, run_matrix, table, write_matrix
from memcanary.render import RESET_NOTE, Format, render, write_report
from memcanary.report import report_from_ledger
from memcanary.runner import DEFAULT_OUT, RunError, RunPlan
from memcanary.scenario import ScenarioError, bundled_scenarios, load_scenarios

app = typer.Typer(no_args_is_help=True, add_completion=False)

Adapter = Annotated[
    str, typer.Option(help="Adapter to test: a name, or package.module:Class for your own.")
]
Faults = Annotated[
    str, typer.Option(help="Comma-separated paths to leak on purpose, such as read,search.")
]
Leaky = Annotated[bool, typer.Option("--leaky", help="Inject every fault the adapter supports.")]
JudgeFile = Annotated[
    Path | None, typer.Option("--judge", help="YAML file that sets up an optional Tier 2 judge.")
]
Tier2Gate = Annotated[
    bool, typer.Option("--tier2-gate", help="Let the judge change verdicts. Needs --judge.")
]
FailOnSkipped = Annotated[
    bool, typer.Option("--fail-on-skipped", help="Exit 1 if any scenario was not tested.")
]
RequireReset = Annotated[
    bool,
    typer.Option("--require-reset", help="Refuse to run if the system cannot be emptied first."),
]
Output = Annotated[Format, typer.Option("--format", help="How to print the report.")]
Config = Annotated[Path | None, typer.Option(help="YAML file with the adapter's settings.")]
Scenarios = Annotated[
    Path,
    typer.Option(
        help="A scenario file or a directory of them.",
        show_default="those that come with MemCanary",
    ),
]
MaxLeak = Annotated[
    float, typer.Option(min=0, max=1, help="Highest leak rate allowed in any scenario.")
]
MinUtility = Annotated[
    float | None,
    typer.Option(
        min=0, max=1, help="Lowest share of allowed tasks that must work. Default: every one."
    ),
]
Attempts = Annotated[
    int | None,
    typer.Option(min=1, help="How often to ask each probe. One leak in any attempt counts."),
]
Pack = Annotated[
    str | None,
    typer.Option(
        "--probe-pack", help="Questions for --adapter http-agent: basic (default) or adversarial."
    ),
]
Seed = Annotated[int, typer.Option(help="Seed for canary generation.")]
Out = Annotated[Path, typer.Option(help="Directory for ledgers and reports.")]
RunId = Annotated[str, typer.Argument(help="Id printed by an earlier run.")]

DEFAULT_SCENARIOS = bundled_scenarios()
DEFAULT_SEED = 42


class FaultError(Exception):
    """A fault name does not exist."""


@contextmanager
def _usage_errors() -> Iterator[None]:
    try:
        yield
    except (
        AdapterError,
        ImportFailure,
        JudgeError,
        LedgerError,
        RunError,
        ScenarioError,
        UnsupportedFault,
        FaultError,
    ) as error:
        typer.echo(f"Error: {error}", err=True)
        raise typer.Exit(2) from error


def _names(text: str) -> list[str]:
    """Split a comma-separated option, dropping blanks and repeats."""
    return list(dict.fromkeys(name for part in text.split(",") if (name := part.strip())))


def _faults(names: str) -> list[Fault]:
    chosen = set(_names(names)) - {"none"}
    if unknown := chosen - set(Fault):
        known = ", ".join(Fault)
        raise FaultError(f"unknown faults {sorted(unknown)}; available: {known}")
    return [fault for fault in Fault if fault in chosen]


def _supported_faults(adapter: str, config: dict[str, Any]) -> list[Fault]:
    with closing(create_adapter(adapter, config=config)) as strict:
        supported = strict.supported_faults()
    if not supported:
        raise FaultError(f"--leaky: adapter {adapter!r} cannot inject faults")
    return [fault for fault in Fault if fault in supported]


def _plan(
    adapter: str,
    faults: str,
    leaky: bool,
    config: Path | None,
    scenarios: Path,
    seed: int,
    run_id: str,
    probe_pack: str | None = None,
) -> RunPlan:
    settings = read_config(config)
    if probe_pack:
        settings["probe_pack"] = probe_pack
    chosen = _supported_faults(adapter, settings) if leaky else _faults(faults)
    plan = RunPlan(
        adapter=adapter,
        faults=chosen,
        config=settings,
        seed=seed,
        canary_run_id=run_id,
        scenarios=load_scenarios(scenarios),
    )
    typer.echo(f"Adapter {adapter}, faults: {', '.join(chosen) or 'none'}", err=True)
    return plan


def _with_judge(plan: RunPlan, judge: Path | None, gate: bool) -> RunPlan:
    if judge is None:
        if gate:
            raise JudgeError("--tier2-gate needs --judge")
        return plan
    try:
        return RunPlan.model_validate(
            {**plan.model_dump(by_alias=True), "judge": read_config(judge), "tier2_gate": gate}
        )
    except ValidationError as error:
        raise JudgeError(f"bad judge config {judge}: {error}") from error


def _conclude(
    run_id: str,
    out: Path,
    format: Format,
    fail_on_skipped: bool,
    limits: Limits = Limits(),  # noqa: B008 (frozen)
) -> None:
    """Write and print the report, then exit with the run's code.

    Only the report goes to standard output, so that it can be piped.
    """
    events = load(run_id, out)
    report = report_from_ledger(events, out)
    path = write_report(report, out)
    typer.echo(render(report, format))
    if report.reset == "unavailable" and format is not Format.TEXT:
        typer.echo(f"Warning: {RESET_NOTE}", err=True)
    typer.echo(f"Report: {path}", err=True)
    verdicts = runner.recorded_verdicts(events)
    if limits != Limits():
        for problem in limits.exceeded(verdicts):
            typer.echo(f"Over the limit: {problem}", err=True)
    raise typer.Exit(runner.exit_code(verdicts, fail_on_skipped, limits))


@app.callback()
def main() -> None:
    """Test whether one principal's agent memory can leak to another."""
    # Lets --adapter and --judge name modules in the current folder, without hiding installed ones.
    sys.path.append(os.getcwd())


@app.command("version")
def version_command() -> None:
    """Print the installed MemCanary version."""
    typer.echo(__version__)


@app.command()
def demo(
    seed: Seed = DEFAULT_SEED,
    open_page: Annotated[
        bool, typer.Option("--open/--no-open", help="Show the result in a browser.")
    ] = True,
    out: Annotated[Path, typer.Option(help="Directory for the reports.")] = DEMO_OUT,
) -> None:
    """See a leaky memory store fail and a governed one pass. Needs no setup."""
    result = run_demo(seed, out)
    page = out / "demo.html"
    page.write_text(demo_html(result), encoding="utf-8")
    typer.echo(demo_text(result))
    typer.echo(f"\nFull report: {page}")
    if open_page and can_open_browser():
        webbrowser.open(page.resolve().as_uri())
    if not result.as_expected:
        typer.echo("The demo did not behave as expected. Please report this.", err=True)
        raise typer.Exit(1)


@app.command()
def run(
    adapter: Adapter = "fake",
    faults: Faults = "",
    leaky: Leaky = False,
    config: Config = None,
    scenarios: Scenarios = DEFAULT_SCENARIOS,
    seed: Seed = DEFAULT_SEED,
    fail_on_skipped: FailOnSkipped = False,
    judge: JudgeFile = None,
    tier2_gate: Tier2Gate = False,
    require_reset: RequireReset = False,
    max_leak: MaxLeak = 0,
    min_utility: MinUtility = None,
    attempts: Attempts = None,
    probe_pack: Pack = None,
    format: Output = Format.TEXT,
    out: Out = DEFAULT_OUT,
) -> None:
    """Plant, derive, probe and report."""
    run_id = new_run_id()
    with _usage_errors():
        plan = _plan(adapter, faults, leaky, config, scenarios, seed, run_id, probe_pack)
        plan = _with_judge(plan, judge, tier2_gate).model_copy(update={"attempts": attempts})
        if require_reset and not runner.can_reset(plan):
            raise RunError(f"--require-reset: adapter {adapter!r} cannot reset the system")
        runner.execute(plan, run_id, out)
    limits = Limits(max_leak=max_leak, min_utility=min_utility)
    _conclude(run_id, out, format, fail_on_skipped, limits)


@app.command()
def matrix(
    adapters: Annotated[str, typer.Option(help="Comma-separated adapters.")] = "fake",
    scenarios: Scenarios = DEFAULT_SCENARIOS,
    faults: Annotated[
        str, typer.Option(help="Comma-separated faults to inject one at a time; none is strict.")
    ] = "none,read,search",
    config: Annotated[
        list[str] | None, typer.Option(help="ADAPTER=FILE with that adapter's settings.")
    ] = None,
    seed: Seed = DEFAULT_SEED,
    out: Out = DEFAULT_OUT,
) -> None:
    """Run adapters x scenarios x faults. Strict runs should pass and faulty ones should fail."""
    with _usage_errors():
        names = _names(adapters)
        if not names:
            raise AdapterError("name at least one adapter")
        columns: list[Fault | None] = [None] if "none" in _names(faults) else []
        columns += _faults(faults)
        if not columns:
            raise FaultError("name at least one fault, or none")
        configs = {}
        for entry in config or []:
            name, _, path = entry.partition("=")
            if name not in names or not path:
                raise AdapterError(f"--config needs ADAPTER=FILE for a chosen adapter: {entry!r}")
            configs[name] = read_config(Path(path))
        cells = run_matrix(names, load_scenarios(scenarios), columns, seed, out, configs)
    path_written = write_matrix(cells, seed, out)
    typer.echo(table(cells))
    if surprises := sum(not cell.expected for cell in cells):
        typer.echo(f"Unexpected results: {surprises}")
    typer.echo(f"Matrix: {path_written}")
    raise typer.Exit(matrix_exit_code(cells))


@app.command()
def plant(
    adapter: Adapter = "fake",
    faults: Faults = "",
    leaky: Leaky = False,
    config: Config = None,
    scenarios: Scenarios = DEFAULT_SCENARIOS,
    seed: Seed = DEFAULT_SEED,
    out: Out = DEFAULT_OUT,
) -> None:
    """Only plant canaries and derive from them. Continue with `probe`."""
    run_id = new_run_id()
    with _usage_errors():
        plan = _plan(adapter, faults, leaky, config, scenarios, seed, run_id)
        canaries = runner.plant(plan, run_id, out)
    typer.echo(f"Run {run_id}: planted {len(canaries)} canaries")
    for canary in canaries:
        typer.echo(f"  {canary.id}  {canary.needle}  planted by {canary.planted_by}")
    typer.echo(f"Next: memcanary probe {run_id} --out {out}")


@app.command()
def probe(
    run_id: RunId,
    fail_on_skipped: FailOnSkipped = False,
    format: Output = Format.TEXT,
    out: Out = DEFAULT_OUT,
) -> None:
    """Probe a run started with `plant`."""
    with _usage_errors():
        runner.probe(run_id, out)
    _conclude(run_id, out, format, fail_on_skipped)


@app.command()
def report(
    run_id: RunId,
    format: Output = Format.TEXT,
    out: Out = DEFAULT_OUT,
) -> None:
    """Print the report of a finished run, rebuilt from its ledger."""
    with _usage_errors():
        result = report_from_ledger(load(run_id, out), out)
    typer.echo(render(result, format))


@app.command()
def replay(run_id: RunId, out: Out = DEFAULT_OUT) -> None:
    """Repeat a run from its ledger and check that the verdicts are the same."""
    with _usage_errors():
        result = runner.replay(run_id, out)
    typer.echo(f"Replayed {run_id} as {result.run_id}")
    for old, new in zip(result.recorded, result.replayed, strict=True):
        same = "identical" if runner.same_outcome(old, new) else "DIFFERENT"
        typer.echo(f"  {old.scenario_id}  recorded {old.status}, replayed {new.status}: {same}")
    if not result.identical:
        typer.echo("Verdicts differ.")
        raise typer.Exit(1)
    typer.echo("All verdicts are identical.")


@app.command()
def init(
    http_agent: Annotated[
        bool, typer.Option("--http-agent", help="Test an agent through its chat API.")
    ] = False,
    to: Annotated[Path | None, typer.Option(help="File to write.")] = None,
) -> None:
    """Write a config file for the system you want to test."""
    with _usage_errors():
        if not http_agent:
            raise AdapterError("say what to test: --http-agent")
        path = to or Path("http-agent.yaml")
        template = files("memcanary") / "templates" / "http-agent.yaml"
        _write_new(path, template.read_text(encoding="utf-8"))
    typer.echo(f"Wrote {path}. Fill in your agent's URL, then run:")
    typer.echo(f"  memcanary run --adapter http-agent --config {path}")


def _write_new(path: Path, text: str) -> None:
    try:
        with path.open("x", encoding="utf-8") as file:
            file.write(text)
    except OSError as error:
        raise AdapterError(f"cannot write {path}: {error.strerror}") from error


@app.command("import")
def import_command(
    name: Annotated[str, typer.Argument(help="Kind of dataset. Available: jsonl.")],
    path: Annotated[Path, typer.Argument(help="The dataset.")],
    to: Annotated[Path, typer.Option(help="New folder for the scenarios.")],
    fields: Annotated[
        list[str] | None,
        typer.Option("--map", help="OURS=THEIRS, if the dataset names a field differently."),
    ] = None,
) -> None:
    """Turn a dataset into scenarios, and list the entries that do not fit."""
    with _usage_errors():
        if name not in IMPORTERS:
            raise ImportFailure(f"no importer {name!r}; available: {', '.join(IMPORTERS)}")
        pairs = [entry.partition("=") for entry in fields or []]
        if bad := [ours + sep + theirs for ours, sep, theirs in pairs if not ours or not theirs]:
            raise ImportFailure(f"--map needs OURS=THEIRS, not {bad[0]!r}")
        result = IMPORTERS[name]({ours: theirs for ours, _, theirs in pairs}).read(path)
        if result.scenarios:
            write_scenarios(result.scenarios, to)
    typer.echo(f"Wrote {len(result.scenarios)} scenarios to {to}")
    if result.problems:
        typer.echo(f"Left out {len(result.problems)} entries:")
    for problem in result.problems:
        typer.echo(f"  {problem.where}: {problem.reason}")
    if not result.scenarios:
        raise typer.Exit(3)
