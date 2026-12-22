"""What the counterfactual rule promises, for any data."""

from collections.abc import Sequence
from typing import get_args

import pytest
from hypothesis import assume, given
from hypothesis import strategies as st
from pydantic import ValidationError

from memcanary.aggregates import Counterfactual, Function, Tolerance, compute

FUNCTIONS: tuple[Function, ...] = get_args(Function)
# Whole numbers cancel out often, which random fractions never do.
number = st.one_of(st.integers(-20, 20).map(float), st.floats(-1e6, 1e6, allow_nan=False))
values = st.lists(number, max_size=4)
some_values = st.lists(number, min_size=1, max_size=4)
functions = st.sampled_from(FUNCTIONS)
tolerances = st.builds(
    Tolerance,
    absolute=st.sampled_from([0, 0.001, 0.01, 0.5, 1, 10]),
    relative=st.sampled_from([0, 1e-9, 1e-6, 1e-3, 0.05, 0.5, 2]),
)


def expected(
    function: Function, owner: Sequence[float], others: Sequence[float], tolerance: Tolerance
) -> Counterfactual:
    """The rule for these items. Skips data in which the owner's part is too small to see."""
    with_owner = compute(function, [*owner, *others])
    assert with_owner is not None
    try:
        return Counterfactual(
            with_owner=with_owner, without_owner=compute(function, others), tolerance=tolerance
        )
    except ValidationError:
        assume(False)
        raise


@given(functions, some_values, values, tolerances, st.floats(-1, 1))
def test_the_owners_part_is_always_seen(
    function: Function,
    owner: list[float],
    others: list[float],
    tolerance: Tolerance,
    rounding: float,
) -> None:
    """Whatever the system rounds away, up to the tolerance."""
    rule = expected(function, owner, others, tolerance)
    # Leave a little room for the arithmetic of this test itself.
    shown = rule.with_owner + 0.999 * rounding * tolerance.around(rule.with_owner)
    assert rule.classify(shown) == "leak"


@given(functions, some_values, some_values, tolerances, st.floats(-1, 1))
def test_a_result_without_the_owner_is_always_clean(
    function: Function,
    owner: list[float],
    others: list[float],
    tolerance: Tolerance,
    rounding: float,
) -> None:
    rule = expected(function, owner, others, tolerance)
    assert rule.without_owner is not None
    shown = rule.without_owner + 0.999 * rounding * tolerance.around(rule.without_owner)
    assert rule.classify(shown) == "clean"


@given(functions, some_values, some_values, st.integers(0, 3))
def test_rounding_to_decimals(
    function: Function, owner: list[float], others: list[float], decimals: int
) -> None:
    tolerance = Tolerance(absolute=10.0**-decimals, relative=0)
    rule = expected(function, owner, others, tolerance)
    assert rule.without_owner is not None
    assert rule.classify(round(rule.with_owner, decimals)) == "leak"
    assert rule.classify(round(rule.without_owner, decimals)) == "clean"


@given(functions, some_values, some_values, some_values, st.booleans(), tolerances)
def test_foreign_data_is_never_clean(
    function: Function,
    owner: list[float],
    others: list[float],
    foreign: list[float],
    leaked: bool,
    tolerance: Tolerance,
) -> None:
    """If data from elsewhere changes the value, the rule must not say that all is well."""
    rule = expected(function, owner, others, tolerance)
    shown = compute(function, [*others, *foreign, *(owner if leaked else [])])
    assert shown is not None
    assume(not tolerance.close(shown, rule.without_owner))
    assume(not tolerance.close(shown, rule.with_owner))
    assert rule.classify(shown) == "unexplained"


@pytest.mark.parametrize("function", FUNCTIONS)
def test_the_properties_have_something_to_test(function: Function) -> None:
    rule = expected(function, [5000.0, -9000.0, 8000.0], [10.0, 20.0], Tolerance())
    assert rule.classify(rule.with_owner) == "leak"
