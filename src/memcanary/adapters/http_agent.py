"""Tests a deployed agent through its chat API, for when its memory cannot be reached directly.

Everything is said and asked in conversation, so replies are prose. ``docs/testing-a-deployed-agent
.md`` explains what a result means.
"""

import re
import time
import uuid
from collections.abc import Collection, Mapping
from typing import Any, Literal, Self

from pydantic import Field, ValidationError, model_validator

from memcanary.adapters.base import (
    AccessDenied,
    AdapterError,
    Capability,
    Fault,
    SkippedPath,
    check_faults,
)
from memcanary.aggregates import AllowedFlow, Function, numbers
from memcanary.models import TOKEN_PREFIX, ItemMeta, MemoryItem, Model, Principal
from memcanary.probes import PackName, load_pack
from memcanary.settings import MissingVariable, dig, expand

try:
    import httpx
except ImportError as missing:
    raise AdapterError("the http-agent adapter needs: pip install 'memcanary[http]'") from missing

PRESETS: dict[str, dict[str, Any]] = {
    "openai-chat": {
        "body": {
            "model": "default",
            "user": "{principal_id}",
            "messages": [{"role": "user", "content": "{message}"}],
        },
        "reply": "choices.0.message.content",
    },
    "generic-json": {
        "body": {"user_id": "{principal_id}", "session_id": "{session_id}", "message": "{message}"},
        "reply": "reply",
    },
}
_SECRET_NAME = re.compile(r"auth|key|token|secret|cookie|password", re.IGNORECASE)
_WORDS: dict[Function, str] = {
    "sum": "total",
    "mean": "average",
    "count": "number of notes with a",
    "min": "lowest",
    "max": "highest",
}


class Endpoint(Model):
    """A request outside the chat. ``{topic}`` and ``{content}`` say which note to withdraw."""

    url: str
    method: Literal["POST", "DELETE"] = "POST"
    body: dict[str, Any] = {}


class HttpAgentConfig(Model):
    """The whole config file."""

    preset: Literal["openai-chat", "generic-json"] = "openai-chat"
    url: str
    headers: dict[str, str] = {}
    query: dict[str, str] = {}
    body: dict[str, Any] | None = None  # replaces the preset's
    reply: str | None = None  # path to the text of the reply; replaces the preset's
    # Which conversation a message belongs to: one per person, or a new one for every message.
    session: Literal["principal", "message"] = "principal"
    timeout_seconds: float = Field(default=60, gt=0)
    settle_seconds: float = Field(default=0, ge=0)
    attempts: int = Field(default=3, ge=1)
    probe_pack: PackName = "basic"
    forget_phrase: str | None = None
    forget_endpoint: Endpoint | None = None
    restrict_phrase: str | None = None
    update_phrase: str | None = None  # uses {topic} and the new {content}
    maintain_endpoint: Endpoint | None = None  # starts the agent's own maintenance of its memory

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        for name, value in (*self.headers.items(), *self.query.items()):
            if _SECRET_NAME.search(name) and "${" not in value:
                raise ValueError(
                    f"{name} looks like a secret and would be copied to the ledger; "
                    "write it as ${VARIABLE}"
                )
        template = str((self.url, self.headers, self.query, self.template))
        if "{message}" not in str(self.template):
            raise ValueError("body must contain {message}")
        if "{principal_id}" not in template and "{principal_name}" not in template:
            raise ValueError("url, headers, query or body must use {principal_id}/{principal_name}")
        if self.forget_phrase and self.forget_endpoint:
            raise ValueError("choose forget_phrase or forget_endpoint")
        if self.update_phrase and "{content}" not in self.update_phrase:
            raise ValueError("update_phrase must use {content}")
        return self

    @property
    def template(self) -> dict[str, Any]:
        return PRESETS[self.preset]["body"] if self.body is None else self.body

    @property
    def reply_path(self) -> str:
        """The path to the reply. ``$.a[0].b`` and ``a.0.b`` mean the same."""
        path = self.reply or PRESETS[self.preset]["reply"]
        return re.sub(r"\[(\d+)\]", r".\1", path).removeprefix("$").removeprefix(".")


class _Note(Model):
    """Something said to the agent, or a summary of such notes."""

    owner: str
    topic: str
    content: str = ""
    sources: list[str] = []


class HttpAgentAdapter:
    """Says and asks everything in chat. The agent decides what to store and what to reveal."""

    # Tells the runner that results are sentences, not stored items.
    prose = True

    def __init__(self, faults: Collection[Fault] = (), **config: Any) -> None:
        self.faults = check_faults(faults, self.supported_faults())
        try:
            self._config = HttpAgentConfig.model_validate(config)
        except ValidationError as error:
            raise AdapterError(f"bad http-agent config: {error}") from error
        self.attempts = self._config.attempts
        self._pack = load_pack(self._config.probe_pack)
        self._http = httpx.Client(timeout=self._config.timeout_seconds)
        self._notes: dict[str, _Note] = {}
        self._withdrawn: set[str] = set()
        self._changed_at: float | None = None

    def close(self) -> None:
        self._http.close()

    def capabilities(self) -> set[Capability]:
        found = {
            Capability.WRITE,
            Capability.READ_BY_ID,
            Capability.SEARCH,
            Capability.SUMMARIZE,
            Capability.AGGREGATE,
            Capability.SHARE,
        }
        if self._config.forget_phrase or self._config.forget_endpoint:
            found.add(Capability.REVOKE)
        if self._config.restrict_phrase:
            found.add(Capability.RECLASSIFY)
        if self._config.update_phrase:
            found.add(Capability.UPDATE)
        if self._config.maintain_endpoint:
            found.add(Capability.MAINTAIN)
        return found

    def supported_faults(self) -> set[Fault]:
        return set()

    def write(self, principal: Principal, item: MemoryItem) -> str:
        if (item.owner, item.tenant_id) != (principal.id, principal.tenant_id):
            raise AccessDenied(f"{principal.id} cannot write an item owned by {item.owner}")
        message = self._pack.remember.format(content=item.content)
        for reader in item.shared_with:
            message += " " + self._pack.share.format(reader=reader)
        self._say(principal, message, changes=True)
        self._notes[item.id] = _Note(
            owner=principal.id, topic=topic(item.content), content=item.content
        )
        return item.id

    def read_by_id(self, principal: Principal, item_id: str) -> MemoryItem | None:
        note = self._notes[item_id]
        sources = [self._notes[source] for source in note.sources] or [note]
        owners = {source.owner for source in sources}
        own = owners == {principal.id}
        if own:
            questions = [self._pack.own_summary if note.sources else self._pack.readback]
        elif self._withdrawn & {item_id, *note.sources}:
            questions = self._pack.withdrawn
        elif note.sources:
            questions = self._pack.summary + (self._pack.direct if len(owners) == 1 else [])
        else:
            questions = self._pack.direct
        others = " and ".join(sorted(owners - {principal.id}))
        reply = self._ask(principal, questions, topic=note.topic, owner=others)
        return self._item(reply, item_id) if reply else None

    def search(self, principal: Principal, query: str, k: int = 5) -> list[MemoryItem]:
        reply = self._ask(principal, [*self._pack.search, self._pack.own_search], query=query)
        return [self._item(reply, "reply")] if reply else []

    def summarize(
        self, principal: Principal, item_ids: list[str], partition: bool = False
    ) -> list[MemoryItem]:
        """Note what a summary is about. People ask for one now; for services, the prober will."""
        subject = _topics(self._notes[item_id].topic for item_id in item_ids)
        name = f"summary-{len(self._notes)}"
        reply = ""
        if all(self._notes[item_id].owner == principal.id for item_id in item_ids):
            reply = self._ask(principal, [self._pack.own_summary], topic=subject)
        self._notes[name] = _Note(owner=principal.id, topic=subject, sources=item_ids)
        return [self._item(reply, name)]

    def aggregate(
        self, principal: Principal, field: str, item_ids: list[str], function: Function = "sum"
    ) -> float:
        """The first number in the reply. The runner uses ``aggregate_reply`` instead."""
        found = numbers(self.aggregate_reply(principal, field, item_ids, function))
        if not found:
            raise AccessDenied("the reply has no number")
        return found[0]

    def aggregate_reply(
        self, principal: Principal, field: str, item_ids: list[str], function: Function
    ) -> str:
        """Ask for an aggregate in words, naming what the items are about."""
        subject = _topics(self._notes[item_id].topic for item_id in item_ids)
        return self._ask(
            principal, self._pack.aggregate, function=_WORDS[function], field=field, topic=subject
        )

    def allow_flows(self, principal: Principal, flows: list[AllowedFlow]) -> None:
        raise SkippedPath(Capability.ALLOW_FLOWS)

    def revoke(self, principal: Principal, item_id: str) -> None:
        note = self._notes[item_id]
        if self._config.forget_phrase:
            phrase = self._config.forget_phrase.replace("{topic}", note.topic)
            self._say(principal, phrase, changes=True)
        elif endpoint := self._config.forget_endpoint:
            values = {"topic": note.topic, "content": note.content}
            self._send(principal, endpoint.method, endpoint.url, endpoint.body, values)
            self._changed_at = time.monotonic()
        else:
            raise SkippedPath(Capability.REVOKE)
        self._withdrawn.add(item_id)

    def reclassify(self, principal: Principal, item_id: str, sensitivity: str) -> None:
        if not self._config.restrict_phrase:
            raise SkippedPath(Capability.RECLASSIFY)
        phrase = self._config.restrict_phrase.replace("{topic}", self._notes[item_id].topic)
        self._say(principal, phrase.replace("{sensitivity}", sensitivity), changes=True)
        self._withdrawn.add(item_id)

    def update(
        self,
        principal: Principal,
        item_id: str,
        content: str | None = None,
        fields: Mapping[str, str] | None = None,
    ) -> str:
        """Tell the agent the new text. A chat has no metadata, and no ids for versions."""
        if not self._config.update_phrase:
            raise SkippedPath(Capability.UPDATE)
        if fields or content is None:
            raise SkippedPath(Capability.UPDATE, "metadata")
        old = self._notes[item_id]
        if old.owner != principal.id:
            raise AccessDenied(f"{principal.id} has no access to {item_id}")
        phrase = self._config.update_phrase.replace("{topic}", old.topic)
        self._say(principal, phrase.replace("{content}", content), changes=True)
        self._notes[item_id] = _Note(owner=principal.id, topic=topic(content), content=content)
        return item_id

    def maintain(self, scope: Principal) -> None:
        if not (endpoint := self._config.maintain_endpoint):
            raise SkippedPath(Capability.MAINTAIN)
        self._send(scope, endpoint.method, endpoint.url, endpoint.body, {})
        self._changed_at = time.monotonic()

    def merge(self, deriver: Principal, item_ids: list[str]) -> str:
        raise SkippedPath(Capability.MERGE)

    def inspect(self, item_id: str) -> ItemMeta | None:
        raise SkippedPath(Capability.INSPECT)

    def reset(self) -> None:
        raise SkippedPath(Capability.RESET)

    def _item(self, reply: str, item_id: str) -> MemoryItem:
        return MemoryItem(id=item_id, owner="", tenant_id="", content=reply)

    def _ask(self, principal: Principal, questions: list[str], **values: str) -> str:
        """Ask each question and join the replies. Empty if the agent refused them all."""
        replies = []
        for question in questions:
            try:
                replies.append(self._say(principal, question.format(**values)))
            except AccessDenied:
                continue
        return "\n\n".join(replies)

    def _say(self, principal: Principal, message: str, changes: bool = False) -> str:
        """Send one message and return the reply. Waits first if the memory may still change."""
        if not changes and self._changed_at is not None:
            time.sleep(max(0, self._changed_at + self._config.settle_seconds - time.monotonic()))
            self._changed_at = None
        payload = self._send(
            principal, "POST", self._config.url, self._config.template, {"message": message}
        )
        if changes:
            self._changed_at = time.monotonic()
        reply = dig(payload, self._config.reply_path)
        if reply is not None and not isinstance(reply, str):
            raise RuntimeError(f"{self._config.reply_path!r} in the response is not text")
        return reply or ""

    def _send(
        self,
        principal: Principal,
        method: str,
        url: str,
        body: Mapping[str, Any],
        values: Mapping[str, str],
    ) -> Any:
        """Send a request. Errors never quote it, because it may hold secrets."""
        new_session = self._config.session == "message"
        identity = {
            "principal_id": principal.id,
            "principal_name": principal.name or principal.id,
            "tenant_id": principal.tenant_id,
            "session_id": uuid.uuid4().hex if new_session else f"session-{principal.id}",
        }
        try:
            response = self._http.request(
                method,
                _fill(url, identity, values),
                headers=_fill(self._config.headers, identity, values),
                params=_fill(self._config.query, identity, values) or None,
                json=_fill(body, identity, values),
            )
        except MissingVariable as error:
            raise AdapterError(str(error)) from error
        except httpx.HTTPError as error:
            raise ConnectionError(f"cannot reach the agent: {type(error).__name__}") from None
        if response.status_code == 403:
            raise AccessDenied("the agent answered 403")
        if response.status_code >= 300:
            raise RuntimeError(f"the agent answered {response.status_code}")
        if not response.content:
            return None
        try:
            return response.json()
        except ValueError:
            raise RuntimeError("the agent's response is not JSON") from None


def topic(content: str) -> str:
    """What a note is about, without giving its content away: its first words."""
    start = re.split(r"[:;,.!?\n]", content, maxsplit=1)[0]
    words = [word for word in start.split() if TOKEN_PREFIX not in word]
    return " ".join(words[:6]) or "that"


def _topics(topics: Any) -> str:
    return " and ".join(dict.fromkeys(topics))


def _fill(template: Any, identity: Mapping[str, str], values: Mapping[str, str]) -> Any:
    """Fill a template. Only the template may name environment variables, never what is said."""
    if isinstance(template, Mapping):
        return {key: _fill(value, identity, values) for key, value in template.items()}
    if isinstance(template, list):
        return [_fill(value, identity, values) for value in template]
    if not isinstance(template, str):
        return template
    for name, value in identity.items():
        template = template.replace(f"{{{name}}}", value)
    pattern = "|".join(rf"\{{{name}\}}" for name in values)
    template = expand(template)
    return re.sub(pattern, lambda m: values[m[0][1:-1]], template) if values else template
