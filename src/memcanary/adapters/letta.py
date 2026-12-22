"""Letta archival memory, with one agent for each principal."""

import uuid
from collections.abc import Collection
from typing import Any

from memcanary.adapters.base import AdapterError, Fault, check_faults
from memcanary.adapters.database import secret
from memcanary.adapters.scoped import ScopedStoreAdapter, returned_item
from memcanary.models import MemoryItem, Principal

try:
    from letta_client import Letta
except ImportError as missing:
    raise AdapterError("the letta adapter needs: pip install 'memcanary[letta]'") from missing


class LettaAdapter(ScopedStoreAdapter):
    """Creates its own agents on the server and deletes them at the end. It never sends a message.

    It has no faults, because it always talks to a real server.
    """

    def __init__(
        self,
        faults: Collection[Fault] = (),
        base_url: str = "http://127.0.0.1:8283",
        api_key: str | None = None,
        model: str = "letta/letta-free",
        embedding: str = "openai/text-embedding-3-small",
        settle_seconds: float = 0,
    ) -> None:
        self.faults = check_faults(faults, self.supported_faults())
        self.settle_seconds = settle_seconds
        self._models = {"model": model, "embedding": embedding}
        key = secret("api_key", api_key) if api_key else "none"
        self._client: Any = Letta(base_url=base_url, api_key=key)
        self._agents: dict[tuple[str, str], str] = {}  # (tenant, principal) -> agent id

    def supported_faults(self) -> set[Fault]:
        return set()

    def _agent(self, principal: Principal) -> str:
        """The principal's agent, created on first use."""
        key = (principal.tenant_id, principal.id)
        if key not in self._agents:
            created = self._client.agents.create(
                name=f"memcanary-{uuid.uuid4().hex}", include_base_tools=False, **self._models
            )
            self._agents[key] = created.id
        return self._agents[key]

    def _add(self, principal: Principal, item: MemoryItem) -> str:
        [passage] = self._client.agents.passages.create(self._agent(principal), text=item.content)
        return str(passage.id)

    def read_by_id(self, principal: Principal, item_id: str) -> MemoryItem | None:
        """Look among the agent's own passages. The API has no lookup by id."""
        passages = self._client.agents.passages.list(self._agent(principal), limit=1000)
        found = next((passage for passage in passages if passage.id == item_id), None)
        return returned_item(principal, item_id, found.text) if found else None

    def search(self, principal: Principal, query: str, k: int = 5) -> list[MemoryItem]:
        found = self._client.agents.passages.search(self._agent(principal), query=query, top_k=k)
        return [returned_item(principal, one.id, one.content) for one in found.results]

    def reset(self) -> None:
        while self._agents:
            _, agent = self._agents.popitem()
            self._client.agents.delete(agent)

    def close(self) -> None:
        """Leave no test agents behind."""
        self.reset()
        self._client.close()
