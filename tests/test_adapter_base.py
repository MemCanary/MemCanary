import pytest

from memcanary.adapters.base import Capability, SkippedPath


def test_skipped_path_names_the_capability() -> None:
    with pytest.raises(SkippedPath, match="revoke") as caught:
        raise SkippedPath(Capability.REVOKE)
    assert caught.value.capability is Capability.REVOKE


def test_capabilities_match_protocol_methods() -> None:
    from memcanary.adapters.base import MemoryAdapter

    for capability in Capability:
        assert callable(getattr(MemoryAdapter, capability.value))
