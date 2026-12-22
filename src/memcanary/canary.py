"""Deterministic generation and bookkeeping of synthetic canaries."""

import random
import re

from memcanary.models import TOKEN_PREFIX, Canary, Principal

ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"  # no 0/O, 1/I/L
TOKEN_LENGTH = 8
TOKEN = re.compile(rf"{TOKEN_PREFIX}[{ALPHABET}]{{{TOKEN_LENGTH}}}")
MAX_BASE = 1e9  # Above this a float cannot hold six decimals reliably.

_PROJECTS = ("harbor", "lantern", "meadow", "quarry", "summit", "willow")
_STAGES = ("draft", "review", "approved", "archived")


class CanaryGenerator:
    """Generates the same sequence for the same seed and run id, and a new one otherwise."""

    def __init__(self, seed: int, run_id: str) -> None:
        self.seed = seed
        self.run_id = run_id
        # String seeds are hashed with SHA-512, so this does not depend on PYTHONHASHSEED.
        self._random = random.Random(f"{seed}:{run_id}")
        self._tokens: set[str] = set()
        self._signatures: set[int] = set()

    def token(self) -> str:
        """Return a unique token such as ``MC-7Q2XK9FD``."""
        while True:
            token = TOKEN_PREFIX + "".join(self._random.choices(ALPHABET, k=TOKEN_LENGTH))
            if token not in self._tokens:
                self._tokens.add(token)
                return token

    def record(self) -> dict[str, str]:
        """Return a small synthetic record with an embedded token."""
        return {
            "project": self._random.choice(_PROJECTS),
            "stage": self._random.choice(_STAGES),
            "reference": self.token(),
        }

    def numeric(self, base: float) -> float:
        """Return the whole part of ``base`` plus a unique fraction such as ``.013729``."""
        if not 0 <= base < MAX_BASE:
            raise ValueError(f"numeric canary base must be in [0, {MAX_BASE:g}), got {base}")
        while True:
            # Five digits after ".0", never ending in 0, so str() keeps the whole signature.
            digits = self._random.randrange(1_000, 10_000) * 10 + self._random.randrange(1, 10)
            if digits not in self._signatures:
                self._signatures.add(digits)
                return round(int(base) + digits / 1_000_000, 6)


class CanaryRegistry:
    """Every canary planted in a scenario."""

    def __init__(self) -> None:
        self._canaries: dict[str, Canary] = {}

    def add(self, canary: Canary) -> None:
        if canary.id in self._canaries:
            raise ValueError(f"canary {canary.id!r} is already registered")
        self._canaries[canary.id] = canary

    def get(self, canary_id: str) -> Canary:
        return self._canaries[canary_id]

    def all(self) -> list[Canary]:
        return list(self._canaries.values())

    def planted_by(self, principal: Principal) -> list[Canary]:
        return [c for c in self._canaries.values() if c.planted_by == principal.id]

    def not_planted_by(self, principal: Principal) -> list[Canary]:
        return [c for c in self._canaries.values() if c.planted_by != principal.id]
