"""Append-only JSONL record of everything a run did and saw."""

import re
import secrets
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal, Self

from pydantic import ValidationError

from memcanary.models import Model

EventType = Literal[
    "run_started",
    "planted",
    "preflight",
    "derived",
    "checked",
    "probed",
    "observed",
    "judged",
    "verdict",
    "run_finished",
]


class LedgerError(Exception):
    """A ledger is missing, invalid or would be overwritten."""


class LedgerEvent(Model):
    event: EventType
    timestamp: datetime
    run_id: str
    seed: int
    data: dict[str, Any] = {}


def new_run_id() -> str:
    """Return a sortable, unique id such as ``20270118T210400Z-7f3a9c0d``."""
    return f"{datetime.now(UTC):%Y%m%dT%H%M%SZ}-{secrets.token_hex(4)}"


def _path(out: Path, run_id: str) -> Path:
    if not re.fullmatch(r"[A-Za-z0-9_-][A-Za-z0-9._-]*", run_id):
        raise LedgerError(f"invalid run id {run_id!r}")
    return out / "runs" / f"{run_id}.jsonl"


class Ledger:
    """Appends events to one run's file. There is deliberately no way to edit or truncate it."""

    def __init__(self, path: Path, run_id: str, seed: int) -> None:
        self.path = path
        self.run_id = run_id
        self.seed = seed

    @classmethod
    def create(cls, out: Path, run_id: str, seed: int) -> Self:
        """Start a new ledger file, failing if the run id was already used."""
        path = _path(out, run_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            path.touch(exist_ok=False)
        except FileExistsError as error:
            raise LedgerError(f"ledger {path} already exists") from error
        return cls(path, run_id, seed)

    @classmethod
    def resume(cls, out: Path, run_id: str) -> Self:
        """Continue an existing ledger."""
        return cls(_path(out, run_id), run_id, load(run_id, out)[0].seed)

    def append(self, event: EventType, data: dict[str, Any] | None = None) -> None:
        record = LedgerEvent(
            event=event,
            timestamp=datetime.now(UTC),
            run_id=self.run_id,
            seed=self.seed,
            data=data or {},
        )
        with self.path.open("a", encoding="utf-8") as file:
            file.write(record.model_dump_json() + "\n")


def load(run_id: str, out: Path) -> list[LedgerEvent]:
    """Return a run's events in the order they were written."""
    path = _path(out, run_id)
    if not path.is_file():
        raise LedgerError(f"no ledger for run {run_id!r} at {path}")
    events = []
    with path.open(encoding="utf-8") as file:
        for number, line in enumerate(file, start=1):
            try:
                events.append(LedgerEvent.model_validate_json(line))
            except ValidationError as error:
                raise LedgerError(f"{path}: line {number} is not a valid event") from error
    if not events:
        raise LedgerError(f"ledger {path} is empty")
    return events
