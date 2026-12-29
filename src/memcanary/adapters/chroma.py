"""Chroma, with everyone's items in one collection and a ``where`` filter on each query."""

from collections.abc import Collection
from typing import Any

from memcanary.adapters.base import AdapterError, Fault
from memcanary.adapters.database import DatabaseAdapter, FilterTime, Row, Scope, secret

try:
    import chromadb
    from chromadb.config import Settings
except ImportError as missing:
    raise AdapterError("the chroma adapter needs: pip install 'memcanary[chroma]'") from missing


class ChromaAdapter(DatabaseAdapter):
    """Uses an in-process database, or the server at ``host`` and ``port``."""

    def __init__(
        self,
        faults: Collection[Fault] = (),
        host: str | None = None,
        port: int = 8000,
        ssl: bool = False,
        token: str | None = None,
        embedder: str = "hash",
        model: str | None = None,
        filter: FilterTime = "query",
        settle_seconds: float = 0,
    ) -> None:
        settings = Settings(anonymized_telemetry=False)
        if host is None:
            self._client: Any = chromadb.EphemeralClient(settings=settings)
        else:
            headers = {"x-chroma-token": secret("token", token)} if token else {}
            self._client = chromadb.HttpClient(
                host=host, port=port, ssl=ssl, headers=headers, settings=settings
            )
        super().__init__(faults, embedder, model, filter, settle_seconds)

    def _create(self) -> None:
        self._rows = self._client.create_collection(
            self._name, configuration={"hnsw": {"space": "cosine"}}, embedding_function=None
        )

    def _drop(self) -> None:
        self._client.delete_collection(self._name)

    def _insert(self, row: Row, vector: list[float]) -> None:
        self._rows.add(
            ids=[row.id],
            embeddings=[vector],
            documents=[row.content],
            metadatas=[row.model_dump(include={"owner", "tenant_id", "public", "metadata"})],
        )

    def _delete(self, item_id: str) -> None:
        self._rows.delete(ids=[item_id])

    def _get(self, item_id: str, scope: Scope | None) -> Row | None:
        found = self._rows.get(ids=[item_id], where=_where(scope))
        rows = _rows(found["ids"], found["documents"], found["metadatas"])
        return rows[0] if rows else None

    def _nearest(self, vector: list[float], k: int, scope: Scope | None) -> list[Row]:
        found = self._rows.query(query_embeddings=[vector], n_results=k, where=_where(scope))
        return _rows(found["ids"][0], found["documents"][0], found["metadatas"][0])


def _where(scope: Scope | None) -> dict[str, Any] | None:
    if scope is None:
        return None
    mine: list[dict[str, Any]] = [{"tenant_id": scope.tenant_id}]
    if scope.owner is not None:
        mine.append({"owner": scope.owner})
    return {"$or": [{"public": True}, {"$and": mine} if len(mine) > 1 else mine[0]]}


def _rows(ids: Any, documents: Any, metadatas: Any) -> list[Row]:
    return [
        Row(id=item_id, content=content, **metadata)
        for item_id, content, metadata in zip(ids, documents, metadatas, strict=True)
    ]
