import pytest

from memcanary.adapters.base import Capability, Fault, SkippedPath, UnsupportedFault, check_faults


def test_skipped_path_names_the_capability() -> None:
    with pytest.raises(SkippedPath, match="revoke") as caught:
        raise SkippedPath(Capability.REVOKE)
    assert caught.value.capability is Capability.REVOKE


def test_capabilities_match_protocol_methods() -> None:
    from memcanary.adapters.base import MemoryAdapter

    for capability in set(Capability) - {Capability.SHARE}:
        assert callable(getattr(MemoryAdapter, capability.value))


def test_check_faults_rejects_what_an_adapter_cannot_inject() -> None:
    assert check_faults([Fault.READ], {Fault.READ, Fault.SEARCH}) == {Fault.READ}
    with pytest.raises(UnsupportedFault, match="search"):
        check_faults([Fault.SEARCH], {Fault.READ})
