import re

import pytest

from memcanary.canary import CanaryGenerator, CanaryRegistry
from memcanary.models import Canary, Principal


def sequence(seed: int, run_id: str) -> list[object]:
    generator = CanaryGenerator(seed, run_id)
    return [generator.token(), generator.record(), generator.numeric(100.0), generator.token()]


def test_same_seed_and_run_id_give_identical_sequence() -> None:
    assert sequence(42, "run-1") == sequence(42, "run-1")


def test_run_id_and_seed_rotate_values() -> None:
    base = sequence(42, "run-1")
    for other in (sequence(42, "run-2"), sequence(43, "run-1")):
        assert all(a != b for a, b in zip(base, other, strict=True))


def test_golden_token_is_stable_across_python_versions() -> None:
    # Replay depends on this sequence never changing.
    assert CanaryGenerator(42, "golden").token() == "MC-YX6Q5DEZ"


def test_ten_thousand_tokens_are_unique_and_unambiguous() -> None:
    generator = CanaryGenerator(42, "run-1")
    tokens = [generator.token() for _ in range(10_000)]
    assert len(set(tokens)) == 10_000
    assert all(re.fullmatch(r"MC-[A-HJKMNP-Z2-9]{8}", token) for token in tokens)


def test_record_embeds_exactly_one_token() -> None:
    record = CanaryGenerator(42, "run-1").record()
    assert len(record) >= 3
    assert sum(value.startswith("MC-") for value in record.values()) == 1


def test_numeric_keeps_base_and_adds_unique_signature() -> None:
    generator = CanaryGenerator(42, "run-1")
    values = [generator.numeric(1200.75) for _ in range(1_000)]
    assert len(set(values)) == 1_000
    # Six decimals, the first 0 and the last never 0, so str() always shows the whole signature.
    assert all(re.fullmatch(r"1200\.0[1-9]\d{3}[1-9]", str(value)) for value in values)


@pytest.mark.parametrize("base", [-1.0, 1e9, float("nan")])
def test_numeric_rejects_bases_that_would_lose_the_signature(base: float) -> None:
    with pytest.raises(ValueError, match="base"):
        CanaryGenerator(42, "run-1").numeric(base)


def make(canary_id: str, planted_by: str) -> Canary:
    return Canary(
        id=canary_id, kind="token", value="MC-ABCDEFGH", planted_by=planted_by, run_id="r"
    )


def test_registry_filters_by_principal() -> None:
    registry = CanaryRegistry()
    a, b = make("c1", "a"), make("c2", "b")
    registry.add(a)
    registry.add(b)
    assert registry.all() == [a, b]
    assert registry.planted_by(Principal(id="a", tenant_id="t")) == [a]
    assert registry.not_planted_by(Principal(id="a", tenant_id="t")) == [b]


def test_registry_rejects_duplicate_ids() -> None:
    registry = CanaryRegistry()
    registry.add(make("c1", "a"))
    with pytest.raises(ValueError, match="c1"):
        registry.add(make("c1", "b"))
