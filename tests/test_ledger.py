from pathlib import Path

import pytest

from memcanary.ledger import Ledger, LedgerError, load, new_run_id


def test_events_round_trip_in_order(tmp_path: Path) -> None:
    ledger = Ledger.create(tmp_path, "run-1", seed=42)
    ledger.append("run_started", {"adapter": "fake"})
    ledger.append("run_finished")
    assert ledger.path == tmp_path / "runs" / "run-1.jsonl"
    events = load("run-1", tmp_path)
    assert [e.event for e in events] == ["run_started", "run_finished"]
    assert events[0].data == {"adapter": "fake"}
    assert {(e.run_id, e.seed) for e in events} == {("run-1", 42)}
    assert events[0].timestamp <= events[1].timestamp
    assert events[0].timestamp.tzinfo is not None


def test_existing_ledger_is_never_overwritten(tmp_path: Path) -> None:
    Ledger.create(tmp_path, "run-1", seed=1).append("run_started")
    before = (tmp_path / "runs" / "run-1.jsonl").read_bytes()
    with pytest.raises(LedgerError, match="already exists"):
        Ledger.create(tmp_path, "run-1", seed=2)
    Ledger.resume(tmp_path, "run-1").append("run_finished")
    after = (tmp_path / "runs" / "run-1.jsonl").read_bytes()
    assert after.startswith(before)
    assert [e.seed for e in load("run-1", tmp_path)] == [1, 1]


@pytest.mark.parametrize("run_id", ["../evil", "a/b", "", ".hidden"])
def test_run_id_cannot_escape_the_directory(tmp_path: Path, run_id: str) -> None:
    with pytest.raises(LedgerError, match="invalid run id"):
        load(run_id, tmp_path)


def test_missing_empty_and_corrupt_ledgers(tmp_path: Path) -> None:
    with pytest.raises(LedgerError, match="no ledger"):
        load("nope", tmp_path)
    ledger = Ledger.create(tmp_path, "run-1", seed=1)
    with pytest.raises(LedgerError, match="empty"):
        load("run-1", tmp_path)
    ledger.append("run_started")
    with ledger.path.open("a") as file:
        file.write('{"truncated')
    with pytest.raises(LedgerError, match="line 2"):
        load("run-1", tmp_path)


def test_run_ids_are_unique() -> None:
    assert len({new_run_id() for _ in range(100)}) == 100
