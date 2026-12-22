"""Zep Cloud, with one user and so one graph for each principal.

Not yet run against the real service, which needs a key. See "Blocked" in PROGRESS.md.
"""

from collections.abc import Collection
from typing import Any

from memcanary.adapters.base import AccessDenied, AdapterError, Fault, check_faults
from memcanary.adapters.scoped import ScopedStoreAdapter, returned_item
from memcanary.models import MemoryItem, Principal
from memcanary.settings import MissingVariable, expand

try:
    from zep_cloud import ForbiddenError, NotFoundError
    from zep_cloud.client import Zep
except ImportError as missing:
    raise AdapterError("this adapter needs: pip install 'memcanary[zep]'") from missing


class ZepAdapter(ScopedStoreAdapter):
    """Reads the key from the environment. ``reset`` deletes only users this adapter created.

    It has no faults, because it always talks to a real service.
    """

    def __init__(
        self,
        faults: Collection[Fault] = (),
        api_key: str = "${ZEP_API_KEY}",
        settle_seconds: float = 60,
    ) -> None:
        self.faults = check_faults(faults, self.supported_faults())
        self.settle_seconds = settle_seconds
        if not api_key.startswith("${"):
            raise AdapterError(
                "write api_key as ${NAME}, because the config is copied to the ledger"
            )
        try:
            self._client: Any = Zep(api_key=expand(api_key))
        except MissingVariable as error:
            raise AdapterError(str(error)) from error
        self._users: dict[tuple[str, str], str] = {}  # (tenant, principal) -> Zep's id

    def supported_faults(self) -> set[Fault]:
        return set()

    def _user(self, principal: Principal) -> str:
        """The principal's Zep user, created on first use."""
        key = (principal.tenant_id, principal.id)
        if key not in self._users:
            created = self._client.user.create(user_id="/".join(key))
            self._users[key] = str(created.uuid_)
        return self._users[key]

    def _add(self, principal: Principal, item: MemoryItem) -> str:
        added = self._client.graph.episode.add(
            self._user(principal), data=item.content, type="text"
        )
        if added.episode is None or added.episode.uuid_ is None:
            raise RuntimeError("Zep did not return an episode id")
        return str(added.episode.uuid_)

    def read_by_id(self, principal: Principal, item_id: str) -> MemoryItem | None:
        try:
            found = self._client.graph.episode.get(self._user(principal), item_id)
        except (NotFoundError, ForbiddenError):
            return None
        return returned_item(principal, str(found.uuid_), found.content or "")

    def search(self, principal: Principal, query: str, k: int = 5) -> list[MemoryItem]:
        try:
            page = self._client.graph.search_episodes(
                self._user(principal), query=query, page_size=k
            )
        except ForbiddenError as error:
            raise AccessDenied(f"{principal.id} may not search") from error
        return [
            returned_item(principal, str(found.uuid_), found.content or "")
            for found in (page.items or [])[:k]
        ]

    def reset(self) -> None:
        while self._users:
            _, user = self._users.popitem()
            self._client.user.delete(user)

    def close(self) -> None:
        """Leave no test users behind."""
        self.reset()
