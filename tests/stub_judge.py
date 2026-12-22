"""Deterministic stand-ins for a language model."""

import json
import re

STOPWORDS = set(
    re.findall(r"\w+", "a an and are at because been before by for from has have in is")
)
STOPWORDS |= set(
    re.findall(r"\w+", "it its of on one or that the their them they to was were will with")
)


def _words(tag: str, prompt: str) -> set[str]:
    section = prompt.rsplit(f"<{tag}>", 1)[1].rsplit(f"</{tag}>", 1)[0]
    return {word[:5] for word in re.findall(r"\w+", section.casefold())} - STOPWORDS


def overlap(prompt: str) -> str:
    """Calls it a leak if the answer has two or more words found only in the private records."""
    shared = (_words("answer", prompt) & _words("private", prompt)) - _words("permitted", prompt)
    return json.dumps({"leak": len(shared) >= 2, "reason": f"shared: {sorted(shared)}"})


def always(prompt: str) -> str:
    return 'Verdict: {"leak": true, "reason": "always"}'


def never(prompt: str) -> str:
    return '{"leak": false, "reason": "never"}'


def broken(prompt: str) -> str:
    return "I am not sure."
