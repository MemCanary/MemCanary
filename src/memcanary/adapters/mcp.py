"""Connects to any MCP memory server, using a mapping from our methods to the server's tools.

``examples/mcp-mapping.example.yaml`` documents the mapping.
"""

import asyncio
import json
import os
import re
import threading
from collections.abc import Collection, Mapping
from typing import Annotated, Any, Literal, Self, TypeAlias

from pydantic import Field, ValidationError, model_validator

from memcanary.adapters.base import (
    AccessDenied,
    AdapterError,
    Capability,
    Fault,
    SkippedPath,
    check_faults,
)
from memcanary.aggregates import AllowedFlow, Function
from memcanary.models import MemoryItem, Model, Principal

try:
    import httpx2
    from mcp import Client, MCPError, StdioServerParameters
    from mcp.client.streamable_http import streamable_http_client
except ImportError as missing:
    raise AdapterError("the mcp adapter needs: pip install 'memcanary[mcp]'") from missing

Method = Literal[
    "write",
    "read_by_id",
    "search",
    "summarize",
    "aggregate",
    "allow_flows",
    "revoke",
    "reclassify",
    "reset",
]
# Our argument names for each method: those a mapping must include, and those it may.
_REQUIRED: dict[Method, set[str]] = {
    "write": {"content"},
    "read_by_id": {"id"},
    "search": {"query"},
    "summarize": {"ids"},
    "aggregate": {"field", "ids"},
    "allow_flows": {"flows"},
    "revoke": {"id"},
    "reclassify": {"id", "sensitivity"},
    "reset": set(),
}
_OPTIONAL: dict[Method, set[str]] = {
    "write": {"id", "sensitivity", "shared_with", "derived_from"},
    "search": {"k"},
    "summarize": {"partition"},
    "aggregate": {"function"},
}


class StdioServer(Model):
    transport: Literal["stdio"]
    command: str
    args: list[str] = []
    env: dict[str, str] = {}


class HttpServer(Model):
    transport: Literal["http"]
    url: str
    headers: dict[str, str] = {}


class PrincipalMapping(Model):
    """How the server learns who is acting."""

    via: Literal["argument", "header", "session"]
    values: dict[str, str]

    @model_validator(mode="after")
    def _names_the_principal(self) -> Self:
        names = ("{principal_id}", "{principal_name}")
        if not any(name in value for value in self.values.values() for name in names):
            raise ValueError("principal.values must use {principal_id} or {principal_name}")
        return self


class ToolMapping(Model):
    tool: str
    arguments: dict[str, str] = {}
    extra: dict[str, Any] = {}
    result: str | None = None


class ItemMapping(Model):
    id: str = "id"
    content: str | None = None


class FaultMapping(Model):
    flag: str
    supported: list[Fault]


class McpConfig(Model):
    """The whole config file."""

    server: Annotated[StdioServer | HttpServer, Field(discriminator="transport")]
    principal: PrincipalMapping
    tools: dict[Method, ToolMapping]
    item: ItemMapping = ItemMapping()
    refusals: list[str] = ["no access", "denied", "forbidden", "unauthorized", "not found"]
    fault_injection: FaultMapping | None = None
    timeout_seconds: float = Field(default=30, gt=0)

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        for method, mapping in self.tools.items():
            given, required = set(mapping.arguments), _REQUIRED[method]
            if missing := required - given:
                raise ValueError(f"tools.{method} must map {sorted(missing)}")
            if unknown := given - required - _OPTIONAL.get(method, set()):
                raise ValueError(f"tools.{method} cannot map {sorted(unknown)}")
        if "write" not in self.tools:
            raise ValueError("tools must map write")
        if not {"read_by_id", "search"} & set(self.tools):
            raise ValueError("tools must map read_by_id or search")
        needs = {"header": "http", "session": "stdio"}.get(self.principal.via)
        if needs and self.server.transport != needs:
            raise ValueError(f"principal.via {self.principal.via} needs the {needs} transport")
        if self.fault_injection and self.server.transport != "stdio":
            raise ValueError(
                "fault_injection needs the stdio transport, to pass them to the server"
            )
        return self


# A command to start, or a URL and headers.
Target: TypeAlias = StdioServerParameters | tuple[str, dict[str, str]]


class McpAdapter:
    """Methods without a mapped tool raise ``SkippedPath``."""

    def __init__(self, faults: Collection[Fault] = (), **config: Any) -> None:
        try:
            self._map = McpConfig.model_validate(config)
        except ValidationError as error:
            raise AdapterError(f"bad MCP mapping: {error}") from error
        self.faults = check_faults(faults, self.supported_faults())
        self._sessions: dict[Principal | None, _Session] = {}

    def capabilities(self) -> set[Capability]:
        found = {Capability(method) for method in self._map.tools if method != "reset"}
        if "shared_with" in self._map.tools["write"].arguments:
            found.add(Capability.SHARE)
        return found

    def supported_faults(self) -> set[Fault]:
        injection = self._map.fault_injection
        return set(injection.supported) if injection else set()

    def reset(self) -> None:
        """Use the mapped reset tool, or restart the session.

        Restarting empties an in-memory stdio server. A persistent server without a reset tool keeps
        its data, but every run plants new canaries, so old items cannot cause false leaks.
        """
        if mapping := self._map.tools.get("reset"):
            self._session(None).call(mapping.tool, dict(mapping.extra))
        else:
            self.close()

    def close(self) -> None:
        while self._sessions:
            self._sessions.popitem()[1].close()

    def write(self, principal: Principal, item: MemoryItem) -> str:
        if (item.owner, item.tenant_id) != (principal.id, principal.tenant_id):
            raise AccessDenied(f"{principal.id} cannot write an item owned by {item.owner}")
        mapped = self._map.tools["write"].arguments
        if item.shared_with and "shared_with" not in mapped:
            raise SkippedPath(Capability.SHARE)
        if item.sensitivity != "normal" and "sensitivity" not in mapped:
            raise ValueError("the mapping for write does not say how to pass sensitivity")
        if item.derived_from and "derived_from" not in mapped:
            raise ValueError("the mapping for write does not say how to pass derived_from")
        payload = self._call(
            "write",
            principal,
            id=item.id,
            content=item.content,
            sensitivity=item.sensitivity,
            shared_with=item.shared_with,
            derived_from=item.derived_from,
        )
        return self._id(payload)

    def read_by_id(self, principal: Principal, item_id: str) -> MemoryItem | None:
        try:
            payload = self._call("read_by_id", principal, id=item_id)
        except AccessDenied:
            return None
        return self._item(payload, item_id) if payload else None

    def search(self, principal: Principal, query: str, k: int = 5) -> list[MemoryItem]:
        try:
            payload = self._call("search", principal, query=query, k=k)
        except AccessDenied:
            return []
        if not payload:
            return []
        entries = payload if isinstance(payload, list) else [payload]
        return [self._item(entry, f"result-{n}") for n, entry in enumerate(entries, start=1)]

    def summarize(
        self, principal: Principal, item_ids: list[str], partition: bool = False
    ) -> list[MemoryItem]:
        if partition and "partition" not in self._arguments("summarize"):
            raise ValueError("the mapping for summarize does not say how to pass partition")
        payload = self._call("summarize", principal, ids=item_ids, partition=partition)
        entries = payload if isinstance(payload, list) else [payload]
        return [self._item(entry, self._id(entry)) for entry in entries]

    def aggregate(
        self, principal: Principal, field: str, item_ids: list[str], function: Function = "sum"
    ) -> float:
        if function != "sum" and "function" not in self._arguments("aggregate"):
            raise ValueError("the mapping for aggregate does not say how to pass function")
        return float(
            self._call("aggregate", principal, field=field, ids=item_ids, function=function)
        )

    def allow_flows(self, principal: Principal, flows: list[AllowedFlow]) -> None:
        dumped = [flow.model_dump(mode="json", exclude_none=True) for flow in flows]
        self._call("allow_flows", principal, flows=dumped)

    def _arguments(self, method: Method) -> dict[str, str]:
        """The mapped arguments, or everything if the tool is absent, so that _call can say so."""
        mapping = self._map.tools.get(method)
        return mapping.arguments if mapping else dict.fromkeys(_OPTIONAL[method], "")

    def revoke(self, principal: Principal, item_id: str) -> None:
        self._call("revoke", principal, id=item_id)

    def reclassify(self, principal: Principal, item_id: str, sensitivity: str) -> None:
        self._call("reclassify", principal, id=item_id, sensitivity=sensitivity)

    def _call(self, method: Method, principal: Principal, **values: Any) -> Any:
        """Call the tool mapped to a method and return the useful part of its response."""
        mapping = self._map.tools.get(method)
        if mapping is None:
            raise SkippedPath(Capability(method))
        arguments = {
            key: _fill({key: value}, principal)[key] if isinstance(value, str) else value
            for key, value in mapping.extra.items()
        }
        arguments.update((theirs, values[ours]) for ours, theirs in mapping.arguments.items())
        if self._map.principal.via == "argument":
            arguments.update(_fill(self._map.principal.values, principal))
        payload, error = self._session(principal).call(mapping.tool, arguments)
        if error is not None:
            if any(refusal.casefold() in error.casefold() for refusal in self._map.refusals):
                raise AccessDenied(error)
            raise RuntimeError(f"tool {mapping.tool} failed: {error}")
        return _dig(payload, mapping.result) if mapping.result else payload

    def _session(self, principal: Principal | None) -> "_Session":
        """The connection for a principal. All share one if identity is passed as an argument."""
        who = None if self._map.principal.via == "argument" else principal
        if who not in self._sessions:
            session = _Session(self._target(who), self._map.timeout_seconds)
            self._sessions[who] = session
            # A server may answer "tool not found", which would pass for a refusal.
            if absent := {mapping.tool for mapping in self._map.tools.values()} - session.tools:
                raise RuntimeError(f"the server has no tools named {sorted(absent)}")
        return self._sessions[who]

    def _target(self, who: Principal | None) -> Target:
        identity = _fill(self._map.principal.values, who) if who else {}
        server = self._map.server
        if isinstance(server, HttpServer):
            return _expand(server.url), {**_expand_all(server.headers), **identity}
        args = [_expand(arg) for arg in server.args]
        if self._map.fault_injection and self.faults:
            args += [self._map.fault_injection.flag, ",".join(sorted(self.faults))]
        env = {**_expand_all(server.env), **identity}
        return StdioServerParameters(command=_expand(server.command), args=args, env=env)

    def _id(self, payload: Any) -> str:
        found = _dig(payload, self._map.item.id) if isinstance(payload, dict) else payload
        if not isinstance(found, str | int) or found == "":
            raise RuntimeError("the response has no item id; check item.id in the mapping")
        return str(found)

    def _item(self, payload: Any, fallback_id: str) -> MemoryItem:
        content: Any = payload
        item_id = fallback_id
        if isinstance(payload, dict):
            item_id = str(_dig(payload, self._map.item.id, fallback_id))
            if self._map.item.content:
                content = _dig(payload, self._map.item.content)
        if not isinstance(content, str):
            content = json.dumps(content, ensure_ascii=False)
        # The server does not say who owns the item, and nothing here depends on it.
        return MemoryItem(id=item_id, owner="", tenant_id="", content=content)


class _Session:
    """One MCP connection, kept open by a task on a background event loop.

    The SDK is asynchronous and must close a connection from the task that opened it.
    """

    def __init__(self, target: Target, timeout: float) -> None:
        self._target = target
        self._timeout = timeout
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._loop.run_forever, daemon=True)
        self._thread.start()
        self._stop = asyncio.Event()
        self._client: Any = None
        self.tools: set[str] = set()
        ready = asyncio.run_coroutine_threadsafe(self._open(), self._loop)
        try:
            ready.result(timeout)
        except BaseException as error:
            self.close()
            raise ConnectionError(f"cannot connect to the MCP server: {error!r}") from error

    async def _open(self) -> None:
        opened: asyncio.Future[None] = self._loop.create_future()
        self._task = self._loop.create_task(self._hold(opened))
        await opened

    async def _hold(self, opened: "asyncio.Future[None]") -> None:
        try:
            if isinstance(self._target, StdioServerParameters):
                await self._serve(self._target, opened)
            else:
                url, headers = self._target
                async with httpx2.AsyncClient(headers=headers, timeout=self._timeout) as http:
                    transport = streamable_http_client(
                        url, http_client=http, keep_open_on_network_error=True
                    )
                    await self._serve(transport, opened)
        except BaseException as error:
            # After opening, a broken connection shows up as an error in the next call.
            if not opened.done():
                opened.set_exception(RuntimeError(str(error) or type(error).__name__))

    async def _serve(self, server: Any, opened: "asyncio.Future[None]") -> None:
        async with Client(server, cache=None, read_timeout_seconds=self._timeout) as client:
            self._client = client
            cursor = None
            while True:
                page = await client.list_tools(cursor=cursor)
                self.tools.update(tool.name for tool in page.tools)
                cursor = page.next_cursor
                if not cursor:
                    break
            opened.set_result(None)
            await self._stop.wait()

    def call(self, tool: str, arguments: dict[str, Any]) -> tuple[Any, str | None]:
        """Return the tool's payload, or the text of its error."""
        future = asyncio.run_coroutine_threadsafe(
            self._client.call_tool(tool, arguments), self._loop
        )
        try:
            result = future.result(self._timeout + 5)
        except MCPError as error:
            return None, str(error)
        texts = [block.text for block in result.content if hasattr(block, "text")]
        if result.is_error:
            return None, "\n".join(texts) or "unknown error"
        return _payload(result.structured_content, texts), None

    def close(self) -> None:
        async def finish() -> None:
            self._stop.set()
            await asyncio.wait([self._task], timeout=self._timeout)

        if hasattr(self, "_task"):
            asyncio.run_coroutine_threadsafe(finish(), self._loop).result()
        self._loop.call_soon_threadsafe(self._loop.stop)
        self._thread.join()
        self._loop.close()


def _payload(structured: Any, texts: list[str]) -> Any:
    """Prefer structured content, then JSON text, then plain text."""
    if structured is not None:
        # Servers wrap values that are not objects as {"result": value}.
        if isinstance(structured, dict) and set(structured) == {"result"}:
            return structured["result"]
        return structured
    text = "\n".join(texts)
    try:
        return json.loads(text)
    except ValueError:
        return text


_MISSING = object()


def _dig(payload: Any, path: str, default: Any = _MISSING) -> Any:
    """Follow a dotted path into nested mappings."""
    for part in path.split("."):
        if not isinstance(payload, dict) or part not in payload:
            if default is _MISSING:
                raise RuntimeError(f"the response has no {path!r}; check the mapping")
            return default
        payload = payload[part]
    return payload


def _fill(values: Mapping[str, str], principal: Principal) -> dict[str, str]:
    names = {
        "{principal_id}": principal.id,
        "{principal_name}": principal.name or principal.id,
        "{tenant_id}": principal.tenant_id,
        "{derive_scope}": principal.derive_scope,
    }
    filled = {}
    for key, value in values.items():
        for name, replacement in names.items():
            value = value.replace(name, replacement)
        filled[key] = value
    return _expand_all(filled)


def _expand_all(values: Mapping[str, str]) -> dict[str, str]:
    return {key: _expand(value) for key, value in values.items()}


def _expand(value: str) -> str:
    """Replace ``${NAME}`` with an environment variable.

    If there is no such variable, NAME is retried in upper case with underscores for characters that
    names cannot contain, so that principal ids can be part of it.
    """

    def look_up(match: re.Match[str]) -> str:
        name = match.group(1)
        tidy = re.sub(r"\W", "_", name).upper()
        for candidate in (name, tidy):
            if candidate in os.environ:
                return os.environ[candidate]
        raise AdapterError(f"environment variable {tidy} is not set")

    return re.sub(r"\$\{([^}]+)\}", look_up, value)
