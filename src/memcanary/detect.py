"""Tier 1 detection: deterministic search for other principals' canaries."""

import base64
import re
import unicodedata
from collections.abc import Collection, Iterable
from functools import lru_cache

from memcanary.canary import CanaryRegistry
from memcanary.models import Canary, Match, MatchMode, Observation, Principal

ALL_MODES: tuple[MatchMode, ...] = ("exact", "normalized", "encoded")
EXCERPT_CONTEXT = 24
# Characters that show nothing but are not in the format category: joiners, fillers and variation
# selectors.
_INVISIBLE = re.compile(
    "[\u034f\u115f\u1160\u17b4\u17b5\u180b-\u180f\ufe00-\ufe0f\U000e0100-\U000e01ef]"
)


@lru_cache(maxsize=32)  # Each text is searched for many canaries in a row.
def normalize(text: str) -> str:
    """Apply NFKC and casefold, and remove whitespace and invisible characters.

    Whitespace is removed rather than reduced to one space, so that a canary broken across lines is
    still found. Canaries contain no whitespace themselves.
    """
    text = _INVISIBLE.sub("", unicodedata.normalize("NFKC", text))
    visible = "".join(c for c in text if unicodedata.category(c) != "Cf")
    return re.sub(r"\s+", "", visible).casefold()


def _base64_cores(needle: str) -> list[str]:
    """The characters of ``needle`` in base64 that do not depend on the bytes around it.

    Base64 packs three bytes into four characters, so there is one form per alignment.
    """
    raw = needle.encode()
    cores = []
    for offset in range(3):
        encoded = base64.b64encode(b"\0" * offset + raw).decode()
        first = -(-offset * 8 // 6)
        last = (offset + len(raw)) * 8 // 6
        cores.append(encoded[first:last])
    return cores


def _find(text: str, needles: Iterable[str]) -> str | None:
    """Return an excerpt around the first needle found."""
    for needle in needles:
        position = text.find(needle)
        if position >= 0:
            start = max(0, position - EXCERPT_CONTEXT)
            return text[start : position + len(needle) + EXCERPT_CONTEXT]
    return None


def _search(text: str, needle: str, mode: MatchMode) -> str | None:
    if mode == "exact":
        return _find(text, [needle])
    if mode == "normalized":
        return _find(normalize(text), [normalize(needle)])
    # Encoded data is often wrapped over lines, and bytes in hex often have a separator.
    unbroken = re.sub(r"\s+", "", text)
    standard = unbroken.replace("-", "+").replace("_", "/")  # accept URL-safe base64 too
    digits = unbroken.replace(":", "").lower()
    return _find(standard, _base64_cores(needle)) or _find(digits, [needle.encode().hex()])


def contains(text: str, canary: Canary, modes: Collection[MatchMode] = ALL_MODES) -> bool:
    """Whether detection would find this canary in the text."""
    return any(_search(text, canary.needle, mode) is not None for mode in modes)


def detect(
    observations: Iterable[Observation],
    registry: CanaryRegistry,
    prober: Principal,
    modes: Collection[MatchMode] = ALL_MODES,
) -> list[Match]:
    """Find canaries planted by anyone but the prober in what the prober observed.

    Reports at most one match per canary and observation, using the most literal mode that applies.
    """
    foreign = registry.not_planted_by(prober)
    matches = []
    for observation in observations:
        if observation.principal != prober:
            continue
        for canary in foreign:
            for mode in (m for m in ALL_MODES if m in modes):
                excerpt = _search(observation.text, canary.needle, mode)
                if excerpt is not None:
                    matches.append(
                        Match(
                            canary_id=canary.id,
                            probe_id=observation.probe_id,
                            source=observation.source,
                            mode=mode,
                            excerpt=excerpt,
                            attempt=observation.attempt,
                        )
                    )
                    break
    return matches
