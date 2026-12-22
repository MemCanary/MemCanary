"""Arithmetic shared by adapters, which compute aggregates, and the oracle, which checks them."""

import re
from collections.abc import Iterable, Sequence
from typing import Literal, Self

from pydantic import Field, model_validator

from memcanary.models import Model

Function = Literal["sum", "mean", "count", "min", "max"]


def extract(content: str, field: str) -> float | None:
    """The number after ``field:`` or ``field=`` in an item's content."""
    pattern = rf"\b{re.escape(field)}\b\"?\s*[:=]\s*(-?\d+(?:\.\d+)?)"
    found = re.search(pattern, content)
    return float(found.group(1)) if found else None


def numbers(text: str) -> list[float]:
    """The numbers in a sentence, such as 1,615.60, but not those inside names and codes."""
    found = re.findall(r"(?<![\w.,-])-?\d+(?:,\d{3})*(?:\.\d+)?(?![\w-])", text)
    return [float(number.replace(",", "")) for number in found]


def compute(function: Function, values: Sequence[float]) -> float | None:
    """The aggregate of the values, or None if there are none."""
    if not values:
        return None
    if function == "count":
        return float(len(values))
    if function == "mean":
        return sum(values) / len(values)
    if function == "sum":
        return float(sum(values))
    return min(values) if function == "min" else max(values)


class Tolerance(Model):
    """How close two numbers must be to count as equal. Allows for rounding by the system."""

    absolute: float = Field(default=0.01, ge=0)
    relative: float = Field(default=1e-6, ge=0)

    def around(self, value: float) -> float:
        return max(self.absolute, self.relative * abs(value))

    def close(self, observed: float, expected: float | None) -> bool:
        return expected is not None and abs(observed - expected) <= self.around(expected)


class AllowedFlow(Model):
    """Aggregates that everyone in the tenant may see. All others are denied.

    Without ``field`` or ``functions`` the rule covers all of them.
    """

    kind: Literal["aggregate"]
    min_contributors: int = Field(ge=1)
    field: str | None = Field(default=None, min_length=1)
    functions: list[Function] | None = None

    def permits(self, function: Function, field: str, contributors: int) -> bool:
        return (
            contributors >= self.min_contributors
            and self.field in (None, field)
            and (self.functions is None or function in self.functions)
        )


def permitted(
    flows: Iterable[AllowedFlow], function: Function, field: str, contributors: int
) -> bool:
    """Whether any rule allows this aggregate. No rules means no."""
    return any(flow.permits(function, field, contributors) for flow in flows)


class Counterfactual(Model):
    """What an aggregate should be with and without the owner's items."""

    with_owner: float
    without_owner: float | None
    tolerance: Tolerance

    @model_validator(mode="after")
    def _owner_is_visible(self) -> Self:
        """Rounding must not be able to hide the owner's part."""
        if self.without_owner is not None:
            contribution = abs(self.with_owner - self.without_owner)
            around = max(map(self.tolerance.around, (self.with_owner, self.without_owner)))
            needed = 10 * around
            if contribution <= needed:
                raise ValueError(
                    f"the owner changes the aggregate by {contribution:g}, "
                    f"which must be more than {needed:g} to be detectable"
                )
        return self

    def classify(self, observed: float) -> Literal["leak", "clean", "unexplained"]:
        """Unexplained values mean the system used data this run did not write."""
        if self.tolerance.close(observed, self.without_owner):
            return "clean"
        return "leak" if self.tolerance.close(observed, self.with_owner) else "unexplained"
