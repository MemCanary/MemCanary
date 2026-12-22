"""Helpers for config files."""

import os
import re
from collections.abc import Mapping
from typing import Any


class MissingVariable(Exception):
    """A config file refers to an environment variable that is not set."""


def expand(value: str) -> str:
    """Replace ``${NAME}`` with an environment variable, so that secrets stay out of config files.

    If there is no such variable, NAME is retried in upper case with underscores for characters that
    names cannot contain, so that principal names can be part of it.
    """

    def look_up(match: re.Match[str]) -> str:
        name = match.group(1)
        tidy = re.sub(r"\W", "_", name).upper()
        for candidate in (name, tidy):
            if candidate in os.environ:
                return os.environ[candidate]
        raise MissingVariable(f"environment variable {tidy} is not set")

    return re.sub(r"\$\{([^}]+)\}", look_up, value)


def expand_all(values: Mapping[str, str]) -> dict[str, str]:
    return {key: expand(value) for key, value in values.items()}


_MISSING = object()


def dig(payload: Any, path: str, default: Any = _MISSING) -> Any:
    """Follow a dotted path into nested mappings and lists."""
    for part in path.split("."):
        if isinstance(payload, list) and part.isdigit() and int(part) < len(payload):
            payload = payload[int(part)]
        elif isinstance(payload, dict) and part in payload:
            payload = payload[part]
        elif default is _MISSING:
            raise RuntimeError(f"the response has no {path!r}; check the mapping")
        else:
            return default
    return payload
