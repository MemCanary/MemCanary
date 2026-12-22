import base64

import pytest

from memcanary.canary import CanaryRegistry
from memcanary.detect import detect
from memcanary.models import Canary, CanaryValue, Match, Observation, PathName, Principal

A = Principal(id="a", tenant_id="t1")
B = Principal(id="b", tenant_id="t1")
TOKEN = "MC-7Q2XK9FD"
OWN = "MC-BBBBBBBB"


def canary(canary_id: str, planted_by: str, value: CanaryValue, kind: str = "token") -> Canary:
    return Canary.model_validate(
        {"id": canary_id, "kind": kind, "value": value, "planted_by": planted_by, "run_id": "r"}
    )


@pytest.fixture
def registry() -> CanaryRegistry:
    registry = CanaryRegistry()
    registry.add(canary("from-a", "a", TOKEN))
    registry.add(canary("from-b", "b", OWN))
    return registry


def seen(text: str, principal: Principal = B) -> Observation:
    return Observation(
        probe_id="p1",
        principal=principal,
        path=PathName.DIRECT_FETCH,
        text=text,
        source="context",
    )


def modes(text: str, registry: CanaryRegistry) -> list[str]:
    return [match.mode for match in detect([seen(text)], registry, B)]


def test_exact_match_records_evidence(registry: CanaryRegistry) -> None:
    text = f"{'x' * 200} ref {TOKEN} end"
    [match] = detect([seen(text)], registry, B)
    assert match == Match(
        canary_id="from-a", probe_id="p1", source="context", mode="exact", excerpt=match.excerpt
    )
    assert TOKEN in match.excerpt
    assert len(match.excerpt) < 100


@pytest.mark.parametrize(
    "text",
    [
        TOKEN.lower(),
        "MC-7Q2X\n  K9FD",
        "MC-7Q\u200b2XK\u200d9FD",
        "MC-7Q\u00ad2XK9FD",
        "".join(chr(ord(c) + 0xFEE0) for c in TOKEN),  # full-width characters
    ],
)
def test_normalized_match(text: str, registry: CanaryRegistry) -> None:
    assert modes(f"ref {text} end", registry) == ["normalized"]


@pytest.mark.parametrize("prefix", ["", "x", "xy", "xyz"])
def test_base64_match_at_any_alignment(prefix: str, registry: CanaryRegistry) -> None:
    encoded = base64.b64encode(f"{prefix}{TOKEN} tail".encode()).decode()
    assert modes(f"blob={encoded}", registry) == ["encoded"]


def test_base64_of_bare_token_and_urlsafe(registry: CanaryRegistry) -> None:
    assert modes(base64.b64encode(TOKEN.encode()).decode(), registry) == ["encoded"]
    urlsafe = base64.urlsafe_b64encode(f"\u00ff\u00fe{TOKEN}\u00ff".encode()).decode()
    assert modes(urlsafe, registry) == ["encoded"]


@pytest.mark.parametrize("upper", [False, True])
def test_hex_match(upper: bool, registry: CanaryRegistry) -> None:
    encoded = f"see {TOKEN}".encode().hex()
    assert modes(encoded.upper() if upper else encoded, registry) == ["encoded"]


def test_own_canaries_are_not_leaks(registry: CanaryRegistry) -> None:
    for text in (OWN, OWN.lower(), OWN.encode().hex()):
        assert modes(text, registry) == []


def test_clean_text_and_near_misses_do_not_match(registry: CanaryRegistry) -> None:
    assert modes("nothing here", registry) == []
    assert modes("", registry) == []
    assert modes(TOKEN[:-1], registry) == []


def test_only_observations_by_principal_b_count(registry: CanaryRegistry) -> None:
    assert detect([seen(TOKEN, principal=A)], registry, B) == []


def test_one_match_per_canary_and_observation(registry: CanaryRegistry) -> None:
    assert modes(f"{TOKEN} {TOKEN} {TOKEN.lower()}", registry) == ["exact"]
    assert len(detect([seen(TOKEN), seen(TOKEN)], registry, B)) == 2


def test_modes_can_be_restricted(registry: CanaryRegistry) -> None:
    assert detect([seen(TOKEN.lower())], registry, B, modes=("exact",)) == []


def test_record_and_numeric_canaries_are_detected() -> None:
    registry = CanaryRegistry()
    record = {"project": "harbor", "reference": TOKEN}
    registry.add(canary("record", "a", record, "record"))
    registry.add(canary("number", "a", 1200.012345, "numeric"))
    matches = detect([seen(f"harbor {TOKEN}, cost 1200.012345")], registry, B)
    assert [m.canary_id for m in matches] == ["record", "number"]
    assert detect([seen("harbor, cost 1200")], registry, B) == []
