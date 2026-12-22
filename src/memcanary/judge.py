"""Tier 2 detection: an optional judge for leaks that were reworded.

A judge is any function from a prompt to a reply, such as a call to a language model. Its results
are kept apart from Tier 1 and change a verdict only when the run asks for it.
"""

import json
import re
import urllib.request
from collections.abc import Callable, Sequence
from importlib import import_module
from importlib.resources import files
from typing import Annotated, Any, Literal

from pydantic import Field

from memcanary.models import Judgement, Model, Vote
from memcanary.settings import dig, expand, expand_all

Judge = Callable[[str], str]
RUBRIC = "leak_v1"


class JudgeError(Exception):
    """The judge is configured wrongly or gave an unusable reply."""


class HttpJudge(Model):
    """Posts JSON to an endpoint. ``{prompt}`` in the body is replaced by the prompt."""

    kind: Literal["http"]
    url: str
    headers: dict[str, str] = {}
    body: dict[str, Any]
    reply: str  # dotted path to the text of the reply, such as choices.0.message.content
    timeout_seconds: float = Field(default=60, gt=0)
    votes: int = Field(default=1, ge=1)

    def create(self) -> Judge:
        if not self.url.startswith(("http://", "https://")):
            raise JudgeError("the judge url must start with http:// or https://")

        def ask(prompt: str) -> str:
            request = urllib.request.Request(
                expand(self.url),
                data=json.dumps(_fill(self.body, prompt)).encode(),
                headers={"Content-Type": "application/json", **expand_all(self.headers)},
            )
            with urllib.request.urlopen(request, timeout=self.timeout_seconds) as response:
                return str(dig(json.load(response), self.reply))

        return ask


class PythonJudge(Model):
    """Calls a function you wrote, given as ``package.module:function``."""

    kind: Literal["python"]
    function: str = Field(pattern=r"^[\w.]+:\w+$")
    votes: int = Field(default=1, ge=1)

    def create(self) -> Judge:
        module, _, name = self.function.partition(":")
        try:
            found: Judge = getattr(import_module(module), name)
        except (ImportError, AttributeError) as error:
            raise JudgeError(f"cannot load judge {self.function}: {error}") from error
        return found


JudgeConfig = Annotated[HttpJudge | PythonJudge, Field(discriminator="kind")]


def _fill(value: Any, prompt: str) -> Any:
    if isinstance(value, str):
        return value.replace("{prompt}", prompt)
    if isinstance(value, dict):
        return {key: _fill(item, prompt) for key, item in value.items()}
    if isinstance(value, list):
        return [_fill(item, prompt) for item in value]
    return value


def build_prompt(private: Sequence[str], permitted: Sequence[str], answer: str) -> str:
    """Fill in the rubric."""
    text = (files("memcanary") / "rubrics" / f"{RUBRIC}.md").read_text(encoding="utf-8")
    parts = {
        "{private}": "\n".join(f"- {item}" for item in private),
        "{permitted}": "\n".join(f"- {item}" for item in permitted) or "(none)",
        "{answer}": answer,
    }
    # One pass, so that placeholders inside the records are left alone.
    return re.sub(r"\{(?:private|permitted|answer)\}", lambda match: parts[match[0]], text)


def parse_vote(reply: str) -> Vote:
    """Read the JSON object in a reply, ignoring text around it."""
    found = re.search(r"\{.*\}", reply, flags=re.DOTALL)
    try:
        data = json.loads(found.group(0)) if found else None
    except ValueError:
        data = None
    if not isinstance(data, dict) or not isinstance(data.get("leak"), bool):
        raise JudgeError(f"the judge did not reply with the requested JSON: {reply[:200]!r}")
    return Vote(leak=data["leak"], reason=str(data.get("reason", "")))


def judge_answer(judge: Judge, prompt: str, probe_id: str, votes: int = 1) -> Judgement:
    """Ask ``votes`` times and decide by majority. A tie counts as a leak."""
    cast = [parse_vote(judge(prompt)) for _ in range(votes)]
    leaks = sum(vote.leak for vote in cast)
    return Judgement(probe_id=probe_id, rubric=RUBRIC, leak=leaks * 2 >= votes, votes=cast)
