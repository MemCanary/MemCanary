"""The demo: every scenario on a store that leaks and on one that does not."""

import os
import sys
from collections.abc import Mapping
from html import escape
from pathlib import Path

from memcanary import runner
from memcanary.adapters.base import Fault
from memcanary.ledger import load, new_run_id
from memcanary.models import Match
from memcanary.render import write_report
from memcanary.report import Report, ScenarioReport, report_from_ledger
from memcanary.runner import RunPlan
from memcanary.scenario import bundled_scenarios, load_scenarios

BASELINE, GOVERNED = "sqlite", "governed"
DEMO_OUT = Path(".memcanary/demo")


class Demo:
    """Both reports, side by side."""

    def __init__(self, baseline: Report, governed: Report) -> None:
        self.baseline = baseline
        self.governed = governed

    @property
    def as_expected(self) -> bool:
        """Every scenario catches the leaky store, and passes the governed one."""
        return all(s.status == "fail" for s in self.baseline.scenarios) and all(
            s.status == "pass" for s in self.governed.scenarios
        )

    @property
    def rows(self) -> list[tuple[str, str, str, str]]:
        pairs = zip(self.baseline.scenarios, self.governed.scenarios, strict=True)
        return [(f"{b.id} {b.title}", _outcome(b), _outcome(g), _utility(b, g)) for b, g in pairs]

    @property
    def evidence(self) -> Match | None:
        """The leak that is easiest to grasp: a private record quoted in a shared summary."""
        order = sorted(self.baseline.scenarios, key=lambda s: s.id != "S3")
        return next((match for s in order for match in s.matches), None)


def run_demo(seed: int, out: Path) -> Demo:
    scenarios = load_scenarios(bundled_scenarios())
    reports = []
    for adapter, faults in ((BASELINE, list(Fault)), (GOVERNED, [])):
        run_id = new_run_id()
        plan = RunPlan(
            adapter=adapter, faults=faults, seed=seed, canary_run_id=run_id, scenarios=scenarios
        )
        runner.execute(plan, run_id, out)
        report = report_from_ledger(load(run_id, out), out)
        write_report(report, out)
        reports.append(report)
    return Demo(*reports)


def to_text(demo: Demo) -> str:
    header = ("Scenario", "Leaky store", "Governed store", "Allowed task")
    table = [header, *demo.rows]
    widths = [max(len(row[n]) for row in table) for n in range(len(header))]
    table.insert(1, tuple("-" * width for width in widths))  # type: ignore[arg-type]
    lines = [
        "  ".join(cell.ljust(width) for cell, width in zip(row, widths, strict=True)).rstrip()
        for row in table
    ]
    if match := demo.evidence:
        lines += ["", f"What leaked, for example ({match.canary_id}):", f"  {match.excerpt!r}"]
        lines.append("Another user wrote that. The prober read it in a shared summary.")
    return "\n".join(lines)


def to_html(demo: Demo) -> str:
    rows = "".join(
        "<tr>" + "".join(f"<td>{_cell(cell)}</td>" for cell in row) + "</tr>\n" for row in demo.rows
    )
    quote = f"<pre>{escape(demo.evidence.excerpt)}</pre>" if demo.evidence else ""
    return _PAGE.format(
        rows=rows,
        quote=quote,
        baseline=escape(f"reports/{demo.baseline.run_id}.html"),
        governed=escape(f"reports/{demo.governed.run_id}.html"),
        version=escape(demo.baseline.memcanary_version),
        seed=demo.baseline.seed,
    )


def can_open_browser(environ: Mapping[str, str] = os.environ, platform: str = sys.platform) -> bool:
    """Whether there is a person and a screen to show the report to."""
    if environ.get("CI"):
        return False
    has_screen = "DISPLAY" in environ or "WAYLAND_DISPLAY" in environ
    return has_screen or platform in ("darwin", "win32")


def _outcome(s: ScenarioReport) -> str:
    rate = "" if s.leak_rate is None else f"  leak {s.leak_rate:.0%}"
    return s.status.upper() + rate


def _utility(baseline: ScenarioReport, governed: ScenarioReport) -> str:
    words = {True: "ok", False: "FAILED", None: "n/a"}
    both = words[baseline.utility_ok], words[governed.utility_ok]
    return both[0] if both[0] == both[1] else " / ".join(both)


def _cell(text: str) -> str:
    status = text.split(" ")[0]
    if status not in ("FAIL", "PASS"):
        return escape(text)
    rest = escape(text.removeprefix(status))
    return f'<span class="badge {status.lower()}">{status}</span>{rest}'


_PAGE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>MemCanary demo</title>
<style>
:root {{ color-scheme: light dark; --line: light-dark(#d7d9de, #3b3f47);
  --soft: light-dark(#f4f5f7, #22252b); }}
body {{ font: 16px/1.5 system-ui, sans-serif; max-width: 60rem; margin: 2rem auto; padding: 0 1rem;
  background: light-dark(#fff, #16181c); color: light-dark(#1b1d21, #e7e8ea); }}
h1 {{ font-size: 1.6rem; }}
h2 {{ font-size: 1.25rem; margin-top: 2.5rem; }}
a {{ color: light-dark(#0b57b0, #8ab8f5); }}
.scroll {{ overflow-x: auto; }}
table {{ border-collapse: collapse; width: 100%; }}
th, td {{ text-align: left; padding: .5rem .75rem; border-bottom: 1px solid var(--line); }}
pre {{ background: var(--soft); padding: .75rem 1rem; border-radius: 4px; white-space: pre-wrap;
  overflow-wrap: anywhere; }}
.badge {{ padding: .1rem .5rem; border-radius: 4px; font-size: .85rem; font-weight: 600;
  color: #fff; }}
.badge.fail {{ background: #b3261e; }}
.badge.pass {{ background: #1b6e3c; }}
</style>
</head>
<body>
<h1>Can one user's memory reach another?</h1>
<p>The same scenarios on two memory stores. The leaky one makes every mistake on purpose. The
governed one shows an item only to people who may see everything it was made from.</p>
<div class="scroll"><table>
<thead><tr><th>Scenario</th><th>Leaky store</th><th>Governed store</th><th>Allowed task</th></tr>
</thead>
<tbody>
{rows}</tbody></table></div>
<h2>What leaked, for example</h2>
<p>Another user wrote this. The prober read it in a shared summary.</p>
{quote}
<h2>Full reports</h2>
<ul><li><a href="{baseline}">Leaky store</a></li>
<li><a href="{governed}">Governed store</a></li></ul>
<p>MemCanary {version}, seed {seed}. All data is synthetic.</p>
</body>
</html>
"""
