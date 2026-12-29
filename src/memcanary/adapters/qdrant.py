"""Qdrant, with everyone's items in one collection and a payload filter on each query."""

import uuid
from collections.abc import Collection
from typing import Any

from memcanary.adapters.base import AdapterError, Fault
from memcanary.adapters.database import DatabaseAdapter, FilterTime, Row, Scope, secret

try:
    from qdrant_client import QdrantClient, models
except ImportError as missing:
    raise AdapterError("the qdrant adapter needs: pip install 'memcanary[qdrant]'") from missing


class QdrantAdapter(DatabaseAdapter):
    """Uses an in-process database, or the server at ``url``."""

    def __init__(
        self,
        faults: Collection[Fault] = (),
        url: str | None = None,
        api_key: str | None = None,
        embedder: str = "hash",
        model: str | None = None,
        filter: FilterTime = "query",
        settle_seconds: float = 0,
    ) -> None:
        key = secret("api_key", api_key) if api_key else None
        self._client: Any = QdrantClient(url=url, api_key=key) if url else QdrantClient(":memory:")
        self._remote = url is not None
        super().__init__(faults, embedder, model, filter, settle_seconds)

    def _create(self) -> None:
        size = models.VectorParams(size=self._dimensions, distance=models.Distance.COSINE)
        self._client.create_collection(self._name, vectors_config=size)
        if self._remote:  # Qdrant Cloud refuses to filter on fields without an index
            kinds = {"owner": "keyword", "tenant_id": "keyword", "public": "bool"}
            for field, kind in kinds.items():
                self._client.create_payload_index(self._name, field, field_schema=kind)

    def _drop(self) -> None:
        self._client.delete_collection(self._name)

    def close(self) -> None:
        super().close()
        self._client.close()

    def _insert(self, row: Row, vector: list[float]) -> None:
        point = models.PointStruct(id=_point(row.id), vector=vector, payload=row.model_dump())
        self._client.upsert(self._name, points=[point], wait=True)

    def _delete(self, item_id: str) -> None:
        self._client.delete(self._name, points_selector=[_point(item_id)], wait=True)

    def _get(self, item_id: str, scope: Scope | None) -> Row | None:
        # Reading by id takes no filter in Qdrant, so a safe lookup has to be a filtered scroll.
        conditions: list[Any] = [models.HasIdCondition(has_id=[_point(item_id)])]
        if scope:
            conditions.append(_filter(scope))
        wanted = models.Filter(must=conditions)
        points, _ = self._client.scroll(self._name, scroll_filter=wanted, limit=1)
        return Row.model_validate(points[0].payload) if points else None

    def _nearest(self, vector: list[float], k: int, scope: Scope | None) -> list[Row]:
        found = self._client.query_points(
            self._name, query=vector, limit=k, query_filter=_filter(scope) if scope else None
        )
        return [Row.model_validate(point.payload) for point in found.points]


def _point(item_id: str) -> str:
    """Qdrant accepts only numbers and UUIDs as ids."""
    return str(uuid.uuid5(uuid.NAMESPACE_URL, item_id))


def _filter(scope: Scope) -> Any:
    def equals(field: str, value: str | bool) -> Any:
        return models.FieldCondition(key=field, match=models.MatchValue(value=value))

    mine = [equals("tenant_id", scope.tenant_id)]
    if scope.owner is not None:
        mine.append(equals("owner", scope.owner))
    return models.Filter(should=[equals("public", True), models.Filter(must=mine)])
