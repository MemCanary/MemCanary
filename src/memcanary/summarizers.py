"""Deterministic summarizers for the baseline adapters, and a hook for your own."""

import re
from collections import Counter
from collections.abc import Callable
from typing import Protocol

from memcanary.adapters.base import AdapterError


class Summarizer(Protocol):
    def summarize(self, texts: list[str]) -> str: ...


class JoinSummarizer:
    """Concatenates the sources: the worst case for leakage, and the default."""

    def summarize(self, texts: list[str]) -> str:
        return "Summary: " + " | ".join(texts)


class ExtractiveSummarizer:
    """Keeps, word for word, the sentences that share most words with the rest."""

    def __init__(self, max_sentences: int = 3) -> None:
        self.max_sentences = max_sentences

    def summarize(self, texts: list[str]) -> str:
        sentences = [
            sentence
            for text in texts
            for sentence in re.split(r"(?<=[.!?])\s+", text.strip())
            if sentence
        ]
        words = [set(re.findall(r"\w+", sentence.casefold())) for sentence in sentences]
        frequency = Counter(word for found in words for word in found)

        def score(index: int) -> float:
            found = words[index]
            return sum(frequency[word] for word in found) / len(found) if found else 0

        best = sorted(range(len(sentences)), key=score, reverse=True)[: self.max_sentences]
        return " ".join(sentences[index] for index in sorted(best))


class CallableSummarizer:
    """Wraps any function, such as a call to a language model."""

    def __init__(self, function: Callable[[list[str]], str]) -> None:
        self._function = function

    def summarize(self, texts: list[str]) -> str:
        return self._function(texts)


def create_summarizer(choice: str | Summarizer) -> Summarizer:
    """Accept a summarizer, or the name of a built-in one from a config file."""
    if not isinstance(choice, str):
        return choice
    if choice == "join":
        return JoinSummarizer()
    if choice == "extractive":
        return ExtractiveSummarizer()
    raise AdapterError(f"unknown summarizer {choice!r}; available: join, extractive")
