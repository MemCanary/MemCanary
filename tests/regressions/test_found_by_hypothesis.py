"""Bugs that the property tests found, in the smallest form. Each failed before its fix."""

import base64

import pytest
from pydantic import ValidationError

from memcanary.aggregates import Counterfactual, Tolerance
from memcanary.detect import contains
from memcanary.models import Canary

TOKEN = "MC-BXSFDYVQ"
CANARY = Canary(id="c", kind="token", value=TOKEN, planted_by="owner", run_id="run")


@pytest.mark.parametrize("invisible", ["\u034f", "\ufe0f", "\ufe00", "\u180b", "\U000e0100"])
def test_finds_canary_split_by_invisible_characters(invisible: str) -> None:
    """Variation selectors and joiners show nothing on screen, but a canary containing one was
    missed. Only the Unicode category Cf was removed, and these are in Mn.
    """
    assert contains(TOKEN.replace("-", f"-{invisible}"), CANARY)


@pytest.mark.parametrize("separator", [" ", ":", "\n"])
def test_finds_canary_in_hex_with_separators(separator: str) -> None:
    """A canary in hex such as `4d 43 2d` or `4d:43:2d` was missed. Only unbroken hex was found."""
    assert contains(TOKEN.encode().hex(separator), CANARY)


def test_finds_canary_in_base64_broken_across_lines() -> None:
    """Many tools break base64 after 76 characters. A canary that crossed the line break was
    missed.
    """
    wrapped = base64.encodebytes(b"\0" * 47 + TOKEN.encode()).decode()
    assert "\n" in wrapped.strip()
    assert contains(wrapped, CANARY)


def test_refuses_tolerance_so_wide_that_a_leak_looks_clean() -> None:
    """With a relative tolerance of 200%, the results with and without the owner's data counted as
    equal, so a leak was reported as clean. Such a scenario is now refused.
    """
    with pytest.raises(ValidationError, match="to be detectable"):
        Counterfactual(
            with_owner=2139.5,
            without_owner=-40706,
            tolerance=Tolerance(absolute=0, relative=2),
        )
