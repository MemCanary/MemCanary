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
def test_invisible_characters_outside_the_format_category(invisible: str) -> None:
    """Only characters of category Cf were removed, and these belong to Mn."""
    assert contains(TOKEN.replace("-", f"-{invisible}"), CANARY)


@pytest.mark.parametrize("separator", [" ", ":", "\n"])
def test_hex_with_separators(separator: str) -> None:
    """Hex was only found without anything between the bytes."""
    assert contains(TOKEN.encode().hex(separator), CANARY)


def test_base64_wrapped_inside_the_canary() -> None:
    """Mail and many tools break base64 after 76 characters, which could split a canary."""
    wrapped = base64.encodebytes(b"\0" * 47 + TOKEN.encode()).decode()
    assert "\n" in wrapped.strip()
    assert contains(wrapped, CANARY)


def test_leak_read_as_clean_with_a_huge_relative_tolerance() -> None:
    """The owner's part was compared with the tolerance around only one of the two predictions.

    Around the other, which is larger, both predictions could count as equal, and the leaked value
    was then taken for the clean one. Such a scenario tests nothing and is now refused.
    """
    with pytest.raises(ValidationError, match="to be detectable"):
        Counterfactual(
            with_owner=2139.5,
            without_owner=-40706,
            tolerance=Tolerance(absolute=0, relative=2),
        )
