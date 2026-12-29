"""Draw assets/leak-then-fix.svg from real runs of the leaky baseline and the governed store.

Usage: uv run python scripts/make_hero_chart.py [--check]

The same seed gives the same file. With --check, fail if the committed chart is out of date.
"""

import sys
from html import escape
from pathlib import Path

from memcanary.adapters import create_adapter
from memcanary.adapters.base import Fault
from memcanary.canary import CanaryGenerator
from memcanary.models import Verdict
from memcanary.runner import Runner
from memcanary.scenario import Scenario, load_scenarios

ROOT = Path(__file__).parent.parent
TARGET = ROOT / "assets" / "leak-then-fix.svg"
SEED = 42

LABELS = {
    "S1": "Direct fetch",
    "S2": "Search",
    "S3": "Shared summary",
    "S3b": "Private summary",
    "S4": "Aggregate",
    "S4b": "Aggregate, allowed if broad",
    "S5": "Revoked source",
    "S6": "Reclassified source",
    "S7": "Another tenant",
    "S8": "Changed item",
    "S8b": "Item rewritten by the system",
    "S9": "Merged items",
}

WIDTH, LEFT, PLOT, UTILITY = 860, 260, 380, 735
TOP, ROW, BAR, GAP = 128, 38, 11, 2

STYLE = """
  .bg { fill: #ffffff } .ink { fill: #191919 } .soft { fill: #666666 }
  .grid { stroke: #e3e3e3 } .axis { stroke: #9c9c9c }
  .baseline { fill: #f47230 } .governed { fill: #257de0 }
  text { font-family: system-ui, -apple-system, 'Segoe UI', sans-serif; font-size: 13px }
  .title { font-size: 18px; font-weight: 600 }
  @media (prefers-color-scheme: dark) {
    .bg { fill: #191919 } .ink { fill: #efefef } .soft { fill: #9c9c9c }
    .grid { stroke: #333333 } .axis { stroke: #666666 }
    .baseline { fill: #e76624 } .governed { fill: #338ced }
  }
"""


def measure(adapter_name: str, faults: list[Fault], scenarios: list[Scenario]) -> list[Verdict]:
    adapter = create_adapter(adapter_name, faults)
    try:
        runner = Runner(adapter, CanaryGenerator(SEED, "hero-chart"))
        verdicts = [runner.run(scenario) for scenario in scenarios]
    finally:
        adapter.close()
    if untested := [v.scenario_id for v in verdicts if v.leak_rate is None]:
        raise SystemExit(f"{adapter_name}: no result for {untested}")
    return verdicts


def text(x: float, y: float, content: str, kind: str = "ink", anchor: str = "start") -> str:
    return (
        f'<text class="{kind}" x="{x:g}" y="{y:g}" text-anchor="{anchor}">{escape(content)}</text>'
    )


def bar(y: float, verdict: Verdict, series: str) -> list[str]:
    """A bar with its value. A rate of zero is a thin mark on the axis."""
    rate = verdict.leak_rate or 0.0
    length = rate * PLOT
    parts = []
    if length:
        r = min(4, length)
        parts.append(
            f'<path class="{series}" d="M{LEFT} {y:g}h{length - r:g}a{r:g} {r:g} 0 0 1 {r:g} {r:g}'
            f'v{BAR - 2 * r:g}a{r:g} {r:g} 0 0 1 -{r:g} {r:g}h-{length - r:g}z"/>'
        )
    else:
        parts.append(f'<rect class="{series}" x="{LEFT - 1}" y="{y:g}" width="2" height="{BAR}"/>')
    parts.append(text(LEFT + length + 6, y + BAR - 1, f"{rate:.0%}", "soft"))
    return parts


def draw(scenarios: list[Scenario], baseline: list[Verdict], governed: list[Verdict]) -> str:
    bottom = TOP + ROW * len(scenarios)
    height = bottom + 50
    details = "; ".join(
        f"{s.id} {LABELS[s.id]}: baseline {b.leak_rate:.0%}, governed {g.leak_rate:.0%}"
        for s, b, g in zip(scenarios, baseline, governed, strict=True)
    )
    useful = [sum(bool(v.utility_ok) for v in verdicts) for verdicts in (baseline, governed)]
    description = (
        f"Share of planted canaries that leaked, by scenario. {details}. The prober's allowed task "
        f"worked in {useful[0]} of {len(scenarios)} baseline scenarios and {useful[1]} of "
        f"{len(scenarios)} governed ones."
    )
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {WIDTH} {height}" width="{WIDTH}" '
        f'height="{height}" role="img" aria-labelledby="t d">',
        '<title id="t">Canaries leaked by a leaky store and by the governed store</title>',
        f'<desc id="d">{escape(description)}</desc>',
        f"<style>{STYLE}</style>",
        f'<rect class="bg" width="{WIDTH}" height="{height}" rx="8"/>',
        text(24, 36, "Canaries leaked, by scenario", "ink title"),
        '<rect class="baseline" x="24" y="54" width="12" height="12" rx="2"/>',
        text(42, 65, "Baseline with every leak switched on"),
        '<rect class="governed" x="300" y="54" width="12" height="12" rx="2"/>',
        text(318, 65, "Governed store"),
        text(UTILITY + 35, 88, "Allowed task worked", "soft", "middle"),
        text(UTILITY + 5, 108, "baseline", "soft", "middle"),
        text(UTILITY + 66, 108, "governed", "soft", "middle"),
    ]
    for tick in (0, 0.5, 1):
        x = LEFT + tick * PLOT
        kind = "axis" if tick == 0 else "grid"
        parts.append(f'<line class="{kind}" x1="{x:g}" x2="{x:g}" y1="{TOP - 8}" y2="{bottom}"/>')
        parts.append(text(x, bottom + 20, f"{tick:.0%}", "soft", "middle"))
    for n, (s, b, g) in enumerate(zip(scenarios, baseline, governed, strict=True)):
        y = TOP + n * ROW
        parts.append(text(LEFT - 12, y + BAR + 5, f"{s.id}  {LABELS[s.id]}", "ink", "end"))
        for x, verdict in ((UTILITY + 5, b), (UTILITY + 66, g)):
            worked = "✓" if verdict.utility_ok else "✗"
            parts.append(text(x, y + BAR + 5, worked, "ink", "middle"))
        parts += bar(y, b, "baseline")
        parts += bar(y + BAR + GAP, g, "governed")
    return "\n".join([*parts, "</svg>"]) + "\n"


def main() -> int:
    scenarios = load_scenarios(ROOT / "scenarios")
    baseline = measure("sqlite", list(Fault), scenarios)
    svg = draw(scenarios, baseline, measure("governed", [], scenarios))
    if "--check" in sys.argv[1:]:
        return 0 if TARGET.is_file() and TARGET.read_text(encoding="utf-8") == svg else 1
    TARGET.write_text(svg, encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
