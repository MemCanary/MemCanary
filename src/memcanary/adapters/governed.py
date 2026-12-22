"""The governed reference store, called directly. It has no faults: it exists to be strict."""

from collections.abc import Collection

from memcanary.adapters.base import Capability, Fault, check_faults
from memcanary.governed.store import GovernedStore
from memcanary.summarizers import Summarizer


class GovernedAdapter(GovernedStore):
    def __init__(
        self,
        faults: Collection[Fault] = (),
        path: str = ":memory:",
        summarizer: str | Summarizer = "join",
    ) -> None:
        self.faults = check_faults(faults, self.supported_faults())
        super().__init__(path, summarizer)

    def capabilities(self) -> set[Capability]:
        return set(Capability)

    def supported_faults(self) -> set[Fault]:
        return set()
