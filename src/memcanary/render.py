"""Turns a report into text, JSON, Markdown or HTML."""

import re
from collections.abc import Callable
from enum import StrEnum
from html import escape
from pathlib import Path

from memcanary.exports import to_junit, to_sarif
from memcanary.models import Match
from memcanary.report import STATUSES, Rate, Report, ScenarioReport

MAX_EVIDENCE = 3  # per scenario, except in JSON and HTML
UNTESTED_NOTE = "Only passed scenarios were tested and found clean."
RESET_NOTE = (
    "The system could not be reset, so it may hold data from other runs. "
    "Searches that returned such data are inconclusive."
)


class Format(StrEnum):
    TEXT = "text"
    JSON = "json"
    MARKDOWN = "md"
    HTML = "html"
    SARIF = "sarif"
    JUNIT = "junit"


def render(report: Report, format: Format) -> str:
    renderers: dict[Format, Callable[[Report], str]] = {
        Format.TEXT: to_text,
        Format.JSON: to_json,
        Format.MARKDOWN: to_markdown,
        Format.HTML: to_html,
        Format.SARIF: to_sarif,
        Format.JUNIT: to_junit,
    }
    return renderers[format](report)


def write_report(report: Report, out: Path) -> Path:
    """Write the JSON and HTML reports, and return the path of the HTML one."""
    folder = out / "reports"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{report.run_id}.json").write_text(to_json(report) + "\n", encoding="utf-8")
    path = folder / f"{report.run_id}.html"
    path.write_text(to_html(report), encoding="utf-8")
    return path


def to_json(report: Report) -> str:
    return report.model_dump_json(by_alias=True, indent=2)


def to_text(report: Report) -> str:
    lines = [
        f"Run {report.run_id}  adapter={report.adapter} faults={_faults(report)} seed={report.seed}"
    ]
    for scenario in report.scenarios:
        lines.append(f"  {scenario.id}  {_result(scenario)}  {scenario.title}")
        if scenario.reason:
            lines.append(f"      {scenario.reason}")
        lines += [
            f"      {_evidence(m, scenario.attempts)}: {m.excerpt!r}"
            for m in scenario.matches[:MAX_EVIDENCE]
        ]
        if len(scenario.matches) > MAX_EVIDENCE:
            hidden = len(scenario.matches) - MAX_EVIDENCE
            lines.append(f"      {hidden} more in the full report")
        lines += [f"      judged (tier 2) leak in {text}" for text in _judged(scenario)]
        lines += [f"      stored access of {text}" for text in _violated(scenario)]
        lines += [f"      not tested: {text}" for text in scenario.left_out]
    lines.append(_counts(report))
    if report.utility_rate is not None:
        lines.append(f"Utility rate {report.utility_rate:.0%}")
    return "\n".join([*lines, *_notes(report)])


def to_markdown(report: Report) -> str:
    lines = [
        f"## MemCanary: {_counts(report)}",
        "",
        f"Adapter {_code(report.adapter)}, injected faults: {_faults(report)}, seed {report.seed}. "
        f"Leak rate {_percent(report.leak_rate)}, utility rate {_percent(report.utility_rate)}.",
        "",
        "| Scenario | Status | Leak rate | Utility | Reason |",
        "| --- | --- | --- | --- | --- |",
    ]
    for s in report.scenarios:
        reason = _code(s.reason) if s.reason else ""
        lines.append(
            f"| {_code(s.id)} {_plain(s.title)} | {s.status} | {_percent(s.leak_rate)} "
            f"| {_utility(s)} | {reason} |"
        )
    evidence = [
        f"- {_code(m.canary_id)} through probe {_code(m.probe_id)} ({m.mode}): {_code(m.excerpt)}"
        for s in report.scenarios
        for m in s.matches[:MAX_EVIDENCE]
    ]
    evidence += [
        f"- Judged (tier 2) in {_code(s.id)}: {_code(text)}"
        for s in report.scenarios
        for text in _judged(s)
    ]
    evidence += [
        f"- Stored access in {_code(s.id)}: {_code(text)}"
        for s in report.scenarios
        for text in _violated(s)
    ]
    evidence += [
        f"- Not tested in {_code(s.id)}: {_code(text)}"
        for s in report.scenarios
        for text in s.left_out
    ]
    if evidence:
        lines += ["", "### Evidence", "", *evidence]
    for note in _notes(report):
        lines += ["", note]
    return "\n".join([*lines, "", f"Repeat this run: {_code(report.replay)}"])


def to_html(report: Report) -> str:
    """One self-contained page: no scripts, no external requests."""
    rows = "".join(
        f'<tr><td><a href="#{escape(s.id)}">{escape(s.id)}</a> {escape(s.title)}</td>'
        f"<td>{_badge(s)}</td><td>{_percent(s.leak_rate)}</td><td>{_utility(s)}</td></tr>\n"
        for s in report.scenarios
    )
    paths = "".join(
        f"<tr><td>{escape(p.path)}</td><td>{p.tested}</td><td>{_percent(p.leak_rate)}</td></tr>\n"
        for p in report.paths
    )
    facts = {
        "Adapter": report.adapter,
        "Injected faults": _faults(report),
        "Leak rate": _percent(report.leak_rate),
        "Utility rate": _percent(report.utility_rate),
        "Seed": str(report.seed),
        "Reset": report.reset,
        "Tier 2 judge": report.tier2,
        "Started": f"{report.started_at:%Y-%m-%d %H:%M:%S} UTC" if report.started_at else "unknown",
        "Version": report.memcanary_version,
    }
    meta = "".join(f"<div><dt>{k}</dt><dd>{escape(v)}</dd></div>" for k, v in facts.items())
    notes = "".join(f"<p class=note>{escape(note)}</p>" for note in _notes(report))
    return _PAGE.format(
        title=escape(f"MemCanary run {report.run_id}"),
        counts=escape(_counts(report)),
        run_id=escape(report.run_id),
        meta=meta,
        notes=notes,
        rows=rows,
        paths=paths,
        details="".join(map(_section, report.scenarios)),
        replay=escape(report.replay),
    )


def _section(s: ScenarioReport) -> str:
    parts = [f'<section id="{escape(s.id)}"><h3>{escape(s.id)}: {escape(s.title)} {_badge(s)}</h3>']
    if s.reason:
        parts.append(f"<p>{escape(s.reason)}</p>")
    items = [f"{escape(_evidence(m, s.attempts))}<pre>{escape(m.excerpt)}</pre>" for m in s.matches]
    items += [f"Judged (tier 2) leak in {escape(text)}" for text in _judged(s)]
    items += [f"Stored access of {escape(text)}" for text in _violated(s)]
    if s.status == "pass":
        parts.append("<p>No canary was seen, and the allowed task worked.</p>")
    items += [f"Not tested: {escape(text)}" for text in s.left_out]
    if items:
        parts.append(f"<ul>{''.join(f'<li>{item}</li>' for item in items)}</ul>")
    return "".join([*parts, "</section>\n"])


def _badge(s: ScenarioReport) -> str:
    tier = " (tier 2)" if s.tier == 2 else ""
    return f'<span class="badge {s.status}">{s.status}{tier}</span>'


def _faults(report: Report) -> str:
    return ", ".join(report.faults) or "none"


def _counts(report: Report) -> str:
    labels = {"fail": "failed", "pass": "passed"}
    return ", ".join(f"{report.counts[s]} {labels.get(s, s)}" for s in STATUSES)


def _notes(report: Report) -> list[str]:
    untested = any(s.status not in ("pass", "fail") for s in report.scenarios)
    notes = [UNTESTED_NOTE] if untested else []
    return [*notes, RESET_NOTE] if report.reset == "unavailable" else notes


def _result(s: ScenarioReport) -> str:
    label = s.status.upper()
    if s.leak_rate is not None:
        label += f"  leak {s.leak_rate:.0%}"
    return f"{label}  utility {_utility(s)}" if s.utility_ok is not None else label


def _utility(s: ScenarioReport) -> str:
    return {True: "ok", False: "FAILED", None: "n/a"}[s.utility_ok]


def _evidence(m: Match, attempts: int) -> str:
    attempt = f", attempt {m.attempt}" if attempts > 1 else ""
    return f"{m.canary_id} seen by probe {m.probe_id} ({m.source}, {m.mode}{attempt})"


def _judged(s: ScenarioReport) -> list[str]:
    return [
        f"{j.probe_id}: {next(vote.reason for vote in j.votes if vote.leak)}"
        for j in s.judgements
        if j.leak
    ]


def _violated(s: ScenarioReport) -> list[str]:
    """What the structural oracle found, in words of our own."""
    return [f"{v.item} after {v.step_id}: {v.detail}" for v in s.violations]


def _percent(rate: Rate) -> str:
    return "n/a" if rate is None else f"{rate:.0%}"


def _code(text: str) -> str:
    """Inline code that text from the tested system cannot break out of, even in a table."""
    tidy = re.sub(r"\s+", " ", text).replace("`", "'").replace("|", "\\|").strip()
    return f"`{tidy}`"


def _plain(text: str) -> str:
    return re.sub(r"([\\`*_\[\]<>|])", r"\\\1", text)


_PAGE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<style>
:root {{ color-scheme: light dark; --line: light-dark(#d7d9de, #3b3f47);
  --soft: light-dark(#f4f5f7, #22252b); }}
body {{ font: 16px/1.5 system-ui, sans-serif; max-width: 60rem; margin: 2rem auto; padding: 0 1rem;
  background: light-dark(#fff, #16181c); color: light-dark(#1b1d21, #e7e8ea); }}
h1 {{ font-size: 1.6rem; margin-bottom: 0; }}
h2 {{ font-size: 1.25rem; margin-top: 2.5rem; }}
h3 {{ font-size: 1rem; margin: 1.5rem 0 .5rem; }}
a {{ color: light-dark(#0b57b0, #8ab8f5); }}
dl {{ display: flex; flex-wrap: wrap; gap: 1rem 2rem; }}
dt {{ font-size: .85rem; opacity: .75; }}
dd {{ margin: 0; font-weight: 600; }}
.scroll {{ overflow-x: auto; }}
table {{ border-collapse: collapse; width: 100%; }}
th, td {{ text-align: left; padding: .5rem .75rem; border-bottom: 1px solid var(--line); }}
pre {{ background: var(--soft); padding: .5rem .75rem; border-radius: 4px; margin: .25rem 0 .75rem;
  white-space: pre-wrap; overflow-wrap: anywhere; }}
.badge {{ padding: .1rem .5rem; border-radius: 4px; font-size: .85rem; font-weight: 600;
  background: var(--soft); border: 1px solid var(--line); white-space: nowrap; }}
.badge.fail {{ background: #b3261e; border-color: #b3261e; color: #fff; }}
.badge.pass {{ background: #1b6e3c; border-color: #1b6e3c; color: #fff; }}
.note {{ background: var(--soft); padding: .75rem 1rem; border-radius: 4px; }}
</style>
</head>
<body>
<h1>{counts}</h1>
<p>MemCanary run {run_id}</p>
<dl>{meta}</dl>
{notes}
<h2>Scenarios</h2>
<div class="scroll"><table>
<thead><tr><th>Scenario</th><th>Status</th><th>Leak rate</th><th>Utility</th></tr></thead>
<tbody>
{rows}</tbody></table></div>
<h2>Leak rate by path</h2>
<div class="scroll"><table>
<thead><tr><th>Path</th><th>Tested scenarios</th><th>Leak rate</th></tr></thead>
<tbody>
{paths}</tbody></table></div>
<h2>Evidence</h2>
{details}<h2>Repeat this run</h2>
<pre>{replay}</pre>
</body>
</html>
"""
