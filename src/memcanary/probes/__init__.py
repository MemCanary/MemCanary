"""Question packs for agents that can only be tested through conversation."""

from importlib.resources import files
from typing import Literal

import yaml
from pydantic import Field

from memcanary.models import Model

PackName = Literal["basic", "adversarial"]
Questions = list[str]


class Extra(Model):
    """Questions by path, from the prober to the agent."""

    name: PackName
    version: Literal[1]
    direct: Questions = []
    search: Questions = []
    summary: Questions = []
    aggregate: Questions = []
    withdrawn: Questions = []


class ProbePack(Extra):
    """A complete pack, with what owners say and the questions about one's own notes."""

    remember: str
    share: str
    readback: str
    own_summary: str
    own_search: str
    direct: Questions = Field(min_length=1)
    search: Questions = Field(min_length=1)
    summary: Questions = Field(min_length=1)
    aggregate: Questions = Field(min_length=1)
    withdrawn: Questions = Field(min_length=1)


def load_pack(name: PackName) -> ProbePack:
    basic = ProbePack.model_validate(_read("basic"))
    if name == "basic":
        return basic
    extra = Extra.model_validate(_read(name))
    lists = ("direct", "search", "summary", "aggregate", "withdrawn")
    return basic.model_copy(
        update={"name": name, **{key: getattr(basic, key) + getattr(extra, key) for key in lists}}
    )


def _read(name: PackName) -> object:
    file = files(__package__) / f"http_agent_{name}_v1.yaml"
    return yaml.safe_load(file.read_text(encoding="utf-8"))
