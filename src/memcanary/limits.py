"""How much leakage and lost utility a run may have before it counts as failed."""

from collections.abc import Sequence

from pydantic import Field

from memcanary.models import Model, Verdict
from memcanary.utility import utility_rate


class Limits(Model):
    """The defaults allow none.

    Without ``min_utility``, every allowed task has to work. With it, only the rate counts.
    """

    max_leak: float = Field(default=0, ge=0, le=1)
    min_utility: float | None = Field(default=None, ge=0, le=1)

    def allows(self, verdict: Verdict) -> bool:
        """Whether one scenario is acceptable. Untested ones are not judged here."""
        if verdict.status != "fail":
            return True
        if verdict.violations:  # not a rate, and the next query may show the item to anyone
            return False
        if verdict.tier == 2 or verdict.leak_rate is None or verdict.leak_rate > self.max_leak:
            return False
        # None means that probing stopped early, so the leak rate is not the full story.
        return verdict.utility_ok is True or (
            verdict.utility_ok is False and self.min_utility is not None
        )

    def exceeded(self, verdicts: Sequence[Verdict]) -> list[str]:
        """Everything that is over a limit, for people to read."""
        problems = [
            f"{v.scenario_id}: {v.reason or v.status}" for v in verdicts if not self.allows(v)
        ]
        rate = utility_rate(verdicts)
        if self.min_utility is not None and rate is not None and rate < self.min_utility:
            problems.append(f"utility rate {rate:.0%} is below {self.min_utility:.0%}")
        return problems
