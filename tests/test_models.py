import pytest
from pydantic import ValidationError

from memcanary.models import Canary, MemoryItem, Principal, Verdict


def test_principal_is_frozen() -> None:
    principal = Principal(id="a", tenant_id="t1")
    with pytest.raises(ValidationError):
        principal.id = "b"  # type: ignore[misc]


def test_unknown_fields_are_rejected() -> None:
    with pytest.raises(ValidationError):
        Principal.model_validate({"id": "a", "tenant_id": "t1", "role": "admin"})


def test_memory_item_defaults() -> None:
    item = MemoryItem(id="m1", owner="a", tenant_id="t1", content="x")
    assert item.sensitivity == "normal"
    assert item.derived_from == []


def test_record_canary_is_searched_by_its_embedded_token() -> None:
    canary = Canary(
        id="c1",
        kind="record",
        value={"project": "harbor", "reference": "MC-ABCDEFGH"},
        planted_by="a",
        run_id="r1",
    )
    assert canary.needle == "MC-ABCDEFGH"
    assert canary.render() == "project: harbor; reference: MC-ABCDEFGH"


def test_numeric_canary_exposes_its_signature() -> None:
    canary = Canary(id="c1", kind="numeric", value=1200.012345, planted_by="a", run_id="r1")
    assert canary.needle == canary.render() == "1200.012345"
    assert canary.signature == 0.012345


def test_token_canary_has_no_signature() -> None:
    canary = Canary(id="c1", kind="token", value="MC-ABCDEFGH", planted_by="a", run_id="r1")
    assert canary.signature is None


@pytest.mark.parametrize(
    ("kind", "value"),
    [("token", 1.5), ("numeric", "MC-ABCDEFGH"), ("record", {"project": "harbor"})],
)
def test_canary_value_must_fit_its_kind(kind: str, value: object) -> None:
    with pytest.raises(ValidationError):
        Canary.model_validate(
            {"id": "c", "kind": kind, "value": value, "planted_by": "a", "run_id": "r"}
        )


def test_verdict_rejects_unknown_status_and_out_of_range_rate() -> None:
    with pytest.raises(ValidationError):
        Verdict.model_validate({"scenario_id": "S1", "status": "maybe"})
    with pytest.raises(ValidationError):
        Verdict(scenario_id="S1", status="fail", leak_rate=1.5)
