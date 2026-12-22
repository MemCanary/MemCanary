"""A badge that says how many of the seven paths passed, and how many were not tested."""

import json
from dataclasses import dataclass
from html import escape

from memcanary.adapters import ADAPTERS
from memcanary.models import PathName
from memcanary.report import Report

LABEL = "MemCanary"
LEFT = "#424242"
# Background and text. Grey is for a run that tested nothing.
_COLOURS = {
    "green": ("#2e7d32", "#ffffff"),
    "yellow": ("#ffca28", "#1f1f1f"),
    "red": ("#c62828", "#ffffff"),
    "grey": ("#616161", "#ffffff"),
}
_NARROW, _WIDE = set("fijlrt/.:· '"), set("mwMWC%")


@dataclass(frozen=True)
class Badge:
    message: str
    colour: str


def summarize(report: Report) -> Badge:
    """A path passes if all its scenarios do. It fails if any of them does."""
    passed = failed = 0
    for path in PathName:
        statuses = {s.status for s in report.scenarios if s.path is path}
        passed += statuses == {"pass"}
        failed += "fail" in statuses
    untested = len(PathName) - passed - failed
    message = f"{passed}/{len(PathName)} paths pass"
    if untested:
        message += f" · {untested} untested"
    if failed:
        return Badge(message, "red")
    if not passed:
        return Badge(message, "grey")
    return Badge(message, "yellow" if untested else "green")


def to_endpoint(report: Report) -> str:
    """JSON for https://shields.io/badges/endpoint-badge."""
    badge = summarize(report)
    background = _COLOURS[badge.colour][0].removeprefix("#")
    return json.dumps(
        {"schemaVersion": 1, "label": LABEL, "message": badge.message, "color": background},
        ensure_ascii=False,
    )


def to_svg(report: Report) -> str:
    badge = summarize(report)
    background, ink = _COLOURS[badge.colour]
    left, right = _width(LABEL), _width(badge.message)
    width = left + right
    message = escape(badge.message)
    title = f"{LABEL}: {message}"
    return f"""\
<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="20" role="img" aria-label="{title}">
<title>{title}</title>
<desc>{escape(_origin(report))}</desc>
<rect width="{width}" height="20" rx="3" fill="{background}"/>
<rect width="{left}" height="20" rx="3" fill="{LEFT}"/>
<rect x="{left - 3}" width="3" height="20" fill="{LEFT}"/>
<g font-family="Verdana,Geneva,DejaVu Sans,sans-serif" font-size="11" text-anchor="middle">
<text x="{left / 2}" y="14" fill="#ffffff" textLength="{left - 12}">{LABEL}</text>
<text x="{left + right / 2}" y="14" fill="{ink}" textLength="{right - 12}">{message}</text>
</g>
</svg>"""


def _origin(report: Report) -> str:
    """Where the badge comes from. Names of your own adapters, settings and addresses stay out."""
    date = f"{report.finished_at:%Y-%m-%d}" if report.finished_at else "unknown"
    adapter = report.adapter if report.adapter in ADAPTERS else "custom"
    faults = "; leaks were injected on purpose" if report.faults else ""
    return (
        f"MemCanary {report.memcanary_version}; {report.schema_}; run on {date}; "
        f"adapter {adapter}{faults}. Self-reported."
    )


def _width(text: str) -> int:
    """Roughly the width in 11px Verdana, with 6px on each side. ``textLength`` hides the rest."""
    return 12 + round(sum(4.2 if c in _NARROW else 9.4 if c in _WIDE else 7 for c in text))
