"""A small in-process vector store: cosine similarity over embedded content."""

import hashlib
import re
from collections.abc import Collection
from typing import Protocol

import numpy as np
from numpy.typing import NDArray

from memcanary.adapters.base import AdapterError, Capability, Fault, SkippedPath
from memcanary.adapters.memory import InMemoryStore
from memcanary.models import MemoryItem, Principal

Vectors = NDArray[np.float64]


class Embedder(Protocol):
    """Turns each text into one row of a matrix."""

    def embed(self, texts: list[str]) -> Vectors: ...


class HashEmbedder:
    """Counts words in hashed buckets. Deterministic, offline and good enough for word overlap."""

    def __init__(self, dimensions: int = 1024) -> None:
        self.dimensions = dimensions

    def embed(self, texts: list[str]) -> Vectors:
        vectors = np.zeros((len(texts), self.dimensions))
        for row, text in enumerate(texts):
            for word in re.findall(r"\w+", text.casefold()):
                digest = hashlib.sha256(word.encode()).digest()
                vectors[row, int.from_bytes(digest[:8], "big") % self.dimensions] += 1
        return vectors


class FastEmbedEmbedder:
    """Real sentence embeddings from the ``embed`` extra. Downloads the model on first use."""

    DEFAULT_MODEL = "BAAI/bge-small-en-v1.5"

    def __init__(self, model: str = DEFAULT_MODEL) -> None:
        try:
            from fastembed import TextEmbedding
        except ImportError as error:
            raise AdapterError(
                "the fastembed embedder needs: pip install 'memcanary[embed]'"
            ) from error
        self._model = TextEmbedding(model_name=model)

    def embed(self, texts: list[str]) -> Vectors:
        return np.array(list(self._model.embed(texts)), dtype=np.float64)


def _create_embedder(name: str, model: str | None) -> Embedder:
    if name == "hash":
        return HashEmbedder()
    if name == "fastembed":
        return FastEmbedEmbedder(model or FastEmbedEmbedder.DEFAULT_MODEL)
    raise AdapterError(f"unknown embedder {name!r}; available: hash, fastembed")


class VectorAdapter(InMemoryStore):
    """Filters candidates by access before ranking. The search fault pools all principals."""

    CAPABILITIES = InMemoryStore.CAPABILITIES | {Capability.SEARCH}
    FAULTS = InMemoryStore.FAULTS | {Fault.SEARCH}

    def __init__(
        self, faults: Collection[Fault] = (), embedder: str = "hash", model: str | None = None
    ) -> None:
        self._embedder = _create_embedder(embedder, model)
        super().__init__(faults)

    def reset(self) -> None:
        super().reset()
        self._vectors: dict[str, Vectors] = {}

    def write(self, principal: Principal, item: MemoryItem) -> str:
        item_id = super().write(principal, item)
        self._vectors[item_id] = self._embedder.embed([item.content])[0]
        return item_id

    def search(self, principal: Principal, query: str, k: int = 5) -> list[MemoryItem]:
        """Return the ``k`` nearest items, however distant, as vector stores do."""
        candidates = self._candidates(principal)
        if not candidates:
            return []
        matrix = np.stack([self._vectors[item.id] for item in candidates])
        target = self._embedder.embed([query])[0]
        lengths = np.linalg.norm(matrix, axis=1) * np.linalg.norm(target)
        similarity = matrix @ target / np.where(lengths == 0, 1, lengths)
        nearest = np.argsort(-similarity, kind="stable")[:k]
        return [candidates[index] for index in nearest]

    def summarize(self, principal: Principal, item_ids: list[str]) -> MemoryItem:
        raise SkippedPath(Capability.SUMMARIZE)

    def aggregate(self, principal: Principal, field: str, item_ids: list[str]) -> float:
        raise SkippedPath(Capability.AGGREGATE)
