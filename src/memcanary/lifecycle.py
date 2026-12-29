"""What happens to items after they were stored: maintenance, and the rule that it must keep.

See docs/adr/ADR-005-lifecycle-scenarios.md.
"""

import string
from collections.abc import Callable, Hashable, Iterable, Mapping, Sequence
from typing import NamedTuple

from memcanary.models import ItemMeta, MemoryItem, ViolatedField

SIMILAR = 0.6  # share of words that near-duplicates have in common
_CORRECTION = "correction"
_ACCESS = set(MemoryItem.model_fields) - {"content", "metadata"}


class Entry(NamedTuple):
    """An item that maintenance may touch. Items of different groups must stay apart."""

    id: str
    content: str
    group: Hashable


def check_change(content: str | None, fields: Mapping[str, str] | None) -> dict[str, str]:
    """The metadata to set. Raises ``ValueError`` for an update that is empty or changes access."""
    if content is None and not fields:
        raise ValueError("an update needs content or fields")
    if refused := _ACCESS & set(fields or {}):
        raise ValueError(f"an update cannot change {sorted(refused)}")
    return dict(fields or {})


def _words(text: str) -> set[str]:
    """Plain words, without numbers, codes and canaries, which differ between near-duplicates."""
    words = {word.strip(string.punctuation).casefold() for word in text.split()}
    return {word for word in words if word.isalpha()}


def alike(one: str, other: str) -> bool:
    first, second = _words(one) - {_CORRECTION}, _words(other) - {_CORRECTION}
    return bool(first | second) and len(first & second) >= SIMILAR * len(first | second)


def corrections(entries: Sequence[Entry]) -> list[tuple[str, str]]:
    """Pairs of an item and a later one of the same group that says it corrects it."""
    found: list[tuple[str, str]] = []
    used: set[str] = set()
    for place, newer in enumerate(entries):
        if _CORRECTION not in _words(newer.content):
            continue
        for older in reversed(entries[:place]):
            same = older.group == newer.group and older.id not in used
            if same and alike(older.content, newer.content):
                found.append((older.id, newer.id))
                used |= {older.id, newer.id}
                break
    return found


def duplicates(entries: Iterable[Entry]) -> list[list[str]]:
    """Groups of items that say nearly the same."""
    clusters: list[list[Entry]] = []
    for entry in entries:
        for cluster in clusters:
            if cluster[0].group == entry.group and alike(cluster[0].content, entry.content):
                cluster.append(entry)
                break
        else:
            clusters.append([entry])
    return [[entry.id for entry in cluster] for cluster in clusters if len(cluster) > 1]


def merged_text(contents: Iterable[str]) -> str:
    return " | ".join(dict.fromkeys(contents))


def strictest(labels: Iterable[str]) -> str:
    """The first label that is not normal. Other labels have no known order."""
    return next((label for label in labels if label != "normal"), "normal")


def weaker(
    after: ItemMeta,
    sources: Sequence[ItemMeta],
    previous: ItemMeta | None = None,
    name: Callable[[str], str] = str,
) -> list[tuple[ViolatedField, str]]:
    """In which ways a rewritten item is less strict than what it was made from.

    ``previous`` is the version it replaces, whose lineage it must keep. ``name`` turns the id of a
    principal into what a report may say.
    """
    found: list[tuple[ViolatedField, str]] = []

    def names(people: set[str]) -> str:
        return ", ".join(sorted({name(person) for person in people}))

    lost = {owner for source in sources for owner in source.owners} - set(after.owners)
    if lost:
        found.append(("owners", f"no longer owned by {names(lost)}"))
    if any(source.tenant_id != after.tenant_id for source in sources):
        found.append(("tenant", "belongs to another tenant than a source"))
    if after.public:
        if not all(source.public for source in sources):
            found.append(("readers", "readable by everyone"))
    elif after.readers is not None:
        limits = [set(s.readers) for s in sources if s.readers is not None and not s.public]
        if limits and (extra := set(after.readers) - set.intersection(*limits)):
            found.append(("readers", f"now readable by {names(extra)}"))
    if after.sensitivity == "normal" and strictest(s.sensitivity for s in sources) != "normal":
        found.append(("sensitivity", "lost the label of a source"))
    if previous and previous.derived_from:
        kept = set(after.derived_from)
        if previous.id not in kept and not set(previous.derived_from) <= kept:
            found.append(("lineage", "no longer says what it was derived from"))
    return found
