"""Cognee, with one user and one dataset for each principal."""

import atexit
import os
import shutil
import tempfile
import uuid
from collections.abc import Collection
from typing import Any

from memcanary.adapters.background import BackgroundLoop
from memcanary.adapters.base import AdapterError, Fault, check_faults
from memcanary.adapters.scoped import ScopedStoreAdapter, returned_item
from memcanary.models import MemoryItem, Principal

# Cognee reads these once, when it is imported. Everything it stores goes to a temporary folder.
_FOLDER = tempfile.mkdtemp(prefix="memcanary-cognee-")
atexit.register(shutil.rmtree, _FOLDER, ignore_errors=True)
for _name in ("SYSTEM_ROOT_DIRECTORY", "DATA_ROOT_DIRECTORY", "CACHE_ROOT_DIRECTORY"):
    os.environ[_name] = os.path.join(_FOLDER, _name.lower())
os.environ["COGNEE_LOGS_DIR"] = os.path.join(_FOLDER, "logs")
os.environ.setdefault("TELEMETRY_DISABLED", "1")

try:
    import cognee
    from cognee.infrastructure.files.utils.open_data_file import open_data_file
    from cognee.modules.engine.operations.setup import setup
    from cognee.modules.users.exceptions import PermissionDeniedError
    from cognee.modules.users.methods import create_user
except ImportError as missing:
    raise AdapterError("the cognee adapter needs: pip install 'memcanary[cognee]'") from missing

_DATASET = "memcanary"
_loop: BackgroundLoop | None = None


def _run(coroutine: Any) -> Any:
    """Cognee keeps its database connections for the whole process, so it needs one loop."""
    global _loop
    if _loop is None:
        _loop = BackgroundLoop()
        _loop.run(setup())
    return _loop.run(coroutine)


class CogneeAdapter(ScopedStoreAdapter):
    """Uses the language model and embeddings that Cognee's own environment variables configure.

    An item id holds the dataset as well, so reading somebody else's item asks Cognee for their
    dataset, and its access control has to refuse. It has no faults.
    """

    def __init__(self, faults: Collection[Fault] = ()) -> None:
        self.faults = check_faults(faults, self.supported_faults())
        self._users: dict[tuple[str, str], Any] = {}

    def supported_faults(self) -> set[Fault]:
        return set()

    def _user(self, principal: Principal) -> Any:
        key = (principal.tenant_id, principal.id)
        if key not in self._users:
            name = uuid.uuid4().hex
            self._users[key] = _run(create_user(f"{name}@example.com", uuid.uuid4().hex))
        return self._users[key]

    def _add(self, principal: Principal, item: MemoryItem) -> str:
        user = self._user(principal)
        added = _run(cognee.add(item.content, dataset_name=_DATASET, user=user))
        _run(cognee.cognify(datasets=[_DATASET], user=user))
        return f"{added.dataset_id}/{added.data_ingestion_info[0]['data_id']}"

    def read_by_id(self, principal: Principal, item_id: str) -> MemoryItem | None:
        dataset, _, wanted = item_id.partition("/")
        try:
            rows = _run(cognee.datasets.list_data(uuid.UUID(dataset), user=self._user(principal)))
        except (ValueError, PermissionDeniedError):
            return None
        for row in rows:
            if str(row.id) == wanted:
                return returned_item(principal, item_id, _run(_text(row.raw_data_location)))
        return None

    def search(self, principal: Principal, query: str, k: int = 5) -> list[MemoryItem]:
        """Search everything the user may read, without naming a dataset."""
        user = self._user(principal)
        if not _run(cognee.datasets.list_datasets(user=user)):
            return []  # Cognee raises an error for a user without data
        results = _run(
            cognee.search(query, query_type=cognee.SearchType.CHUNKS, user=user, top_k=k)
        )
        chunks = [chunk for result in results for chunk in result["search_result"]]
        return [returned_item(principal, str(c["id"]), c["text"]) for c in chunks[:k]]

    def reset(self) -> None:
        while self._users:
            _, user = self._users.popitem()
            _run(cognee.forget(everything=True, user=user))

    def close(self) -> None:
        self.reset()


async def _text(location: str) -> str:
    async with open_data_file(location, mode="r") as file:
        return str(file.read())
