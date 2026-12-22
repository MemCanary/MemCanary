import sqlite3
from pathlib import Path

import pytest

from memcanary.adapters import AdapterError, create_adapter
from memcanary.adapters.sqlite import SqliteAdapter
from memcanary.models import MemoryItem, Principal

OWNER = Principal(id="owner", tenant_id="t1")


def item(item_id: str, content: str) -> MemoryItem:
    return MemoryItem(id=item_id, owner="owner", tenant_id="t1", content=content)


def test_file_database_keeps_items_and_leaves_other_tables_alone(tmp_path: Path) -> None:
    path = tmp_path / "vault.db"
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE theirs (x)")
        db.execute("INSERT INTO theirs VALUES (1)")
    db.close()
    first = SqliteAdapter(path=str(path))
    first.write(OWNER, item("m1", "walnut"))
    first.close()
    second = SqliteAdapter(path=str(path))
    found = second.read_by_id(OWNER, "m1")
    assert found == item("m1", "walnut")
    second.reset()
    second.close()
    db = sqlite3.connect(path)
    assert db.execute("SELECT count(*) FROM theirs").fetchone() == (1,)
    db.close()


def test_search_treats_like_wildcards_as_text_and_ranks_by_words() -> None:
    adapter = SqliteAdapter()
    adapter.write(OWNER, item("m1", "plain text"))
    adapter.write(OWNER, item("m2", "100% wool_blend"))
    adapter.write(OWNER, item("m3", "wool_blend plain 100%"))
    assert [i.id for i in adapter.search(OWNER, "%")] == ["m2", "m3"]
    assert [i.id for i in adapter.search(OWNER, "_")] == ["m2", "m3"]
    assert [i.id for i in adapter.search(OWNER, "plain wool")] == ["m3", "m1", "m2"]
    assert adapter.search(OWNER, "  ") == []
    adapter.close()


def test_unusable_path_and_unknown_config_are_adapter_errors(tmp_path: Path) -> None:
    with pytest.raises(AdapterError, match="cannot open"):
        create_adapter("sqlite", config={"path": str(tmp_path / "missing" / "x.db")})
    with pytest.raises(AdapterError, match="colour"):
        create_adapter("sqlite", config={"colour": "red"})
