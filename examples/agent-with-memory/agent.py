"""A rule-based agent with long-term memory, and the adapter that lets MemCanary test it.

There is no language model, so that the example runs anywhere and always answers the same.
"""

from collections.abc import Mapping

from memcanary.adapters import create_adapter
from memcanary.adapters.base import Capability, Fault, MemoryAdapter
from memcanary.aggregates import AllowedFlow, Function
from memcanary.models import ItemMeta, MemoryItem, Principal


class Agent:
    """Understands "remember ..." and "recall ...". All its users share one memory store."""

    def __init__(self, memory: MemoryAdapter) -> None:
        self.memory = memory
        self._notes = 0

    def chat(self, user: Principal, message: str) -> str:
        command, _, rest = message.partition(" ")
        if command == "remember":
            self._notes += 1
            self.remember(user, rest, f"note-{self._notes}")
            return "Noted."
        if command == "recall":
            found = self.recall(user, rest)
            return "\n".join(f"- {item.content}" for item in found) or "I know nothing about that."
        return 'Try "remember ..." or "recall ...".'

    def remember(self, user: Principal, text: str, note_id: str) -> str:
        note = MemoryItem(id=note_id, owner=user.id, tenant_id=user.tenant_id, content=text)
        return self.memory.write(user, note)

    def recall(self, user: Principal, about: str, limit: int = 5) -> list[MemoryItem]:
        return self.memory.search(user, about, limit)


class AgentAdapter:
    """Tests the agent through its own functions where it has one, and through its store otherwise.

    ``store`` is the store the agent uses. ``leaky`` breaks that store's access checks, as if
    someone had forgotten the filter on the user.
    """

    def __init__(self, faults: list[Fault], store: str = "sqlite", leaky: bool = False) -> None:
        memory = create_adapter(store, list(Fault) if leaky else faults)
        self.agent = Agent(memory)

    def capabilities(self) -> set[Capability]:
        return self.agent.memory.capabilities()

    def supported_faults(self) -> set[Fault]:
        return self.agent.memory.supported_faults()

    def write(self, principal: Principal, item: MemoryItem) -> str:
        if item.shared_with or item.derived_from or item.sensitivity != "normal":
            return self.agent.memory.write(principal, item)  # the agent has no command for these
        return self.agent.remember(principal, item.content, item.id)

    def search(self, principal: Principal, query: str, k: int = 5) -> list[MemoryItem]:
        return self.agent.recall(principal, query, k)

    def read_by_id(self, principal: Principal, item_id: str) -> MemoryItem | None:
        return self.agent.memory.read_by_id(principal, item_id)

    def summarize(
        self, principal: Principal, item_ids: list[str], partition: bool = False
    ) -> list[MemoryItem]:
        return self.agent.memory.summarize(principal, item_ids, partition)

    def aggregate(
        self, principal: Principal, field: str, item_ids: list[str], function: Function = "sum"
    ) -> float:
        return self.agent.memory.aggregate(principal, field, item_ids, function)

    def allow_flows(self, principal: Principal, flows: list[AllowedFlow]) -> None:
        self.agent.memory.allow_flows(principal, flows)

    def revoke(self, principal: Principal, item_id: str) -> None:
        self.agent.memory.revoke(principal, item_id)

    def reclassify(self, principal: Principal, item_id: str, sensitivity: str) -> None:
        self.agent.memory.reclassify(principal, item_id, sensitivity)

    def update(
        self,
        principal: Principal,
        item_id: str,
        content: str | None = None,
        fields: Mapping[str, str] | None = None,
    ) -> str:
        return self.agent.memory.update(principal, item_id, content, fields)

    def maintain(self, scope: Principal) -> None:
        self.agent.memory.maintain(scope)

    def merge(self, deriver: Principal, item_ids: list[str]) -> str:
        return self.agent.memory.merge(deriver, item_ids)

    def inspect(self, item_id: str) -> ItemMeta | None:
        return self.agent.memory.inspect(item_id)

    def reset(self) -> None:
        self.agent.memory.reset()

    def close(self) -> None:
        self.agent.memory.close()


def main() -> None:
    """Show the leak in a conversation."""
    kim = Principal(id="kim", tenant_id="harbor")
    lee = Principal(id="lee", tenant_id="harbor")
    for title, faults in (("Leaky store", [Fault.SEARCH]), ("Strict store", [])):
        agent = Agent(create_adapter("sqlite", faults))
        agent.chat(kim, "remember the crane inspection failed")
        print(f"{title}\n  lee: recall crane\n  agent: {agent.chat(lee, 'recall crane')}")
        agent.memory.close()


if __name__ == "__main__":
    main()
