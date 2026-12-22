"""What the conformance suite does not cover."""

from typing import Any

import pytest

from memcanary.adapters import AdapterError, create_adapter
from memcanary.models import MemoryItem, Principal

PGVECTOR = {"dsn": "${MEMCANARY_TEST_PGVECTOR_DSN}"}
OWNER = Principal(id="owner", tenant_id="t1")
PROBER = Principal(id="prober", tenant_id="t1")
DATABASES = [
    pytest.param("chroma", {}, marks=pytest.mark.extra("chromadb")),
    pytest.param("qdrant", {}, marks=pytest.mark.extra("qdrant_client")),
    pytest.param("pgvector", PGVECTOR, marks=pytest.mark.pgvector),
]


def write(adapter: Any, who: Principal, name: str, text: str) -> None:
    adapter.write(who, MemoryItem(id=name, owner=who.id, tenant_id=who.tenant_id, content=text))


@pytest.mark.parametrize(("name", "config"), DATABASES)
def test_filtering_after_ranking_reveals_that_others_have_items(
    name: str, config: dict[str, Any]
) -> None:
    results = {}
    for filter in ("query", "after_top_k"):
        adapter = create_adapter(name, config={**config, "filter": filter})
        for n in range(3):
            write(adapter, PROBER, f"mine-{n}", f"walnut bowl number {n} with a carved rim")
        before = len(adapter.search(PROBER, "walnut shelf", k=3))
        for n in range(2):
            write(adapter, OWNER, f"theirs-{n}", "walnut shelf")
        after = adapter.search(PROBER, "walnut shelf", k=3)
        assert not any("shelf" in item.content for item in after)
        results[filter] = (before, len(after))
        adapter.close()
    assert results == {"query": (3, 3), "after_top_k": (3, 1)}


@pytest.mark.parametrize(("name", "config"), DATABASES)
def test_two_adapters_do_not_share_data(name: str, config: dict[str, Any]) -> None:
    one, other = create_adapter(name, config=config), create_adapter(name, config=config)
    write(one, OWNER, "m1", "walnut shelf")
    assert other.read_by_id(OWNER, "m1") is None
    other.close()
    assert one.read_by_id(OWNER, "m1")
    one.close()


@pytest.mark.pgvector
def test_pgvector_cleans_up() -> None:
    import os

    import psycopg

    def tables() -> int:
        with psycopg.connect(os.environ["MEMCANARY_TEST_PGVECTOR_DSN"]) as db:
            row = db.execute("SELECT count(*) FROM pg_tables WHERE tablename LIKE 'memcanary%'")
            return int(row.fetchone()[0])  # type: ignore[index]

    before = tables()
    adapter = create_adapter("pgvector", config=PGVECTOR)
    assert tables() == before + 1
    adapter.close()
    assert tables() == before


@pytest.mark.extra("psycopg")
def test_pgvector_connection_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    pytest.importorskip("psycopg")
    with pytest.raises(AdapterError, match="copied to the ledger"):
        create_adapter("pgvector", config={"dsn": "postgresql://me:hush@db/x"})
    monkeypatch.setenv("DSN", "postgresql://me:hush@127.0.0.1:1/x")
    with pytest.raises(AdapterError) as caught:
        create_adapter("pgvector", config={"dsn": "${DSN}"})
    assert "hush" not in str(caught.value)


@pytest.mark.extra("chromadb")
def test_bad_filter() -> None:
    pytest.importorskip("chromadb")
    with pytest.raises(AdapterError, match="after_top_k"):
        create_adapter("chroma", config={"filter": "never"})
