"""Connects to any MCP memory server, using a mapping from our methods to the server's tools.

``examples/mcp-mapping.example.yaml`` documents the mapping.
"""

import asyncio
import json
import threading
from collections.abc import Collection, Mapping
from typing import Annotated, Any, Literal, Self, TypeAlias

from pydantic import Field, TypeAdapter, ValidationError, model_validator

from memcanary.adapters.base import (
    AccessDenied,
    AdapterError,
    Capability,
    Fault,
    SkippedPath,
    check_faults,
)
from memcanary.aggregates import AllowedFlow, Function
from memcanary.models import ItemMeta, MemoryItem, Model, Principal
from memcanary.settings import dig, expand, expand_all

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
    "update",
    "maintain",
    "merge",
    "inspect",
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
    "update": {"id", "content"},
    "maintain": set(),
    "merge": {"ids"},
    "inspect": {"id"},
}
_OPTIONAL: dict[Method, set[str]] = {
    "write": {"id", "sensitivity", "shared_with", "derived_from"},
    "search": {"k"},
    "summarize": {"partition"},
    "aggregate": {"function"},
    "update": {"fields"},
}


class StdioServer(Model):
    transport: Literal["stdio"]
    command: str
    args: list[str] = []
    env: dict[str, str] = {}
    # Set this if the server forgets everything when it stops, so that a restart is a reset.
    restart_resets: bool = False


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


class AccessMapping(Model):
    """Where the result of ``inspect`` has each access field, as dotted paths."""

    owners: str = "owners"
    readers: str = "readers"
    public: str = "public"
    tenant_id: str = "tenant_id"
    sensitivity: str = "sensitivity"
    derived_from: str = "derived_from"
    replaced_by: str = "replaced_by"


class FaultMapping(Model):
    flag: str
    supported: list[Fault]


class McpConfig(Model):
    """The whole config file."""

    server: Annotated[StdioServer | HttpServer, Field(discriminator="transport")]
    principal: PrincipalMapping
    tools: dict[Method, ToolMapping]
    item: ItemMapping = ItemMapping()
    access: AccessMapping = AccessMapping()
    refusals: list[str] = ["no access", "denied", "forbidden", "unauthorized", "not found"]
    fault_injection: FaultMapping | None = None
    timeout_seconds: float = Field(default=30, gt=0)
    settle_seconds: float = Field(default=0, ge=0)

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


class ToolInfo(Model):
    """What a server says about one of its tools. Arguments and results are mapped to their type."""

    name: str
    description: str = ""
    inputs: dict[str, str] = {}
    required: frozenset[str] = frozenset()
    outputs: dict[str, str] = {}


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
        self.settle_seconds = self._map.settle_seconds
        self._sessions: dict[Principal | None, _Session] = {}

    @property
    def mapping(self) -> McpConfig:
        return self._map

    def capabilities(self) -> set[Capability]:
        found = {Capability(method) for method in self._map.tools}
        if "shared_with" in self._map.tools["write"].arguments:
            found.add(Capability.SHARE)
        if self._restart_resets():
            found.add(Capability.RESET)
        return found

    def supported_faults(self) -> set[Fault]:
        injection = self._map.fault_injection
        return set(injection.supported) if injection else set()

    def reset(self) -> None:
        """Use the mapped reset tool, or restart a server that is known to forget everything."""
        if mapping := self._map.tools.get("reset"):
            self._session(None).call(mapping.tool, dict(mapping.extra))
        elif self._restart_resets():
            self.close()
        else:
            raise SkippedPath(Capability.RESET)

    def _restart_resets(self) -> bool:
        server = self._map.server
        return isinstance(server, StdioServer) and server.restart_resets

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

    def update(
        self,
        principal: Principal,
        item_id: str,
        content: str | None = None,
        fields: Mapping[str, str] | None = None,
    ) -> str:
        if fields and "fields" not in self._arguments("update"):
            raise SkippedPath(Capability.UPDATE, "metadata")
        payload = self._call("update", principal, id=item_id, content=content, fields=fields)
        found = dig(payload, self._map.item.id) if isinstance(payload, dict) else None
        return str(found) if found else item_id

    def maintain(self, scope: Principal) -> None:
        self._call("maintain", scope)

    def merge(self, deriver: Principal, item_ids: list[str]) -> str:
        return self._id(self._call("merge", deriver, ids=item_ids))

    def inspect(self, item_id: str) -> ItemMeta | None:
        """Called without an identity, because this is an administrator's view."""
        mapping = self._map.tools.get("inspect")
        if mapping is None:
            raise SkippedPath(Capability.INSPECT)
        arguments = {**mapping.extra, mapping.arguments["id"]: item_id}
        payload, error = self._session(None).call(mapping.tool, arguments)
        if error is not None:
            if self._refused(error):
                return None
            raise RuntimeError(f"tool {mapping.tool} failed: {error}")
        found = dig(payload, mapping.result) if mapping.result else payload
        return self._access(item_id, found) if found else None

    def _access(self, item_id: str, payload: Any) -> ItemMeta:
        paths = self._map.access

        def people(path: str) -> list[str] | None:
            found = dig(payload, path)
            if found is None:
                return None
            return [str(one) for one in (found if isinstance(found, list) else [found]) if one]

        replaced = dig(payload, paths.replaced_by)
        return ItemMeta(
            id=item_id,
            tenant_id=str(dig(payload, paths.tenant_id) or ""),
            owners=people(paths.owners) or [],
            readers=people(paths.readers),
            public=bool(dig(payload, paths.public)),
            sensitivity=str(dig(payload, paths.sensitivity) or "normal"),
            derived_from=people(paths.derived_from) or [],
            replaced_by=str(replaced) if replaced else None,
        )

    def _refused(self, error: str) -> bool:
        return any(refusal.casefold() in error.casefold() for refusal in self._map.refusals)

    def _call(self, method: Method, principal: Principal, **values: Any) -> Any:
        """Call the tool mapped to a method and return the useful part of its response."""
        mapping = self._map.tools.get(method)
        if mapping is None:
            raise SkippedPath(Capability(method))
        arguments = {
            key: _fill({key: value}, principal)[key] if isinstance(value, str) else value
            for key, value in mapping.extra.items()
        }
        arguments.update(
            (theirs, values[ours])
            for ours, theirs in mapping.arguments.items()
            if values[ours] is not None
        )
        session = self._session(principal)
        if self._map.principal.via == "argument":
            # A tool that does not take an identity cannot tell users apart, and may refuse extras.
            accepted = session.tools[mapping.tool].inputs
            identity = _fill(self._map.principal.values, principal)
            arguments.update((k, v) for k, v in identity.items() if not accepted or k in accepted)
        payload, error = session.call(mapping.tool, arguments)
        if error is not None:
            if self._refused(error):
                raise AccessDenied(error)
            raise RuntimeError(f"tool {mapping.tool} failed: {error}")
        return dig(payload, mapping.result) if mapping.result else payload

    def _session(self, principal: Principal | None) -> "_Session":
        """The connection for a principal. All share one if identity is passed as an argument."""
        who = None if self._map.principal.via == "argument" else principal
        if who not in self._sessions:
            session = _Session(self._target(who), self._map.timeout_seconds)
            self._sessions[who] = session
            # A server may answer "tool not found", which would pass for a refusal.
            if absent := {mapping.tool for mapping in self._map.tools.values()} - set(
                session.tools
            ):
                raise RuntimeError(f"the server has no tools named {sorted(absent)}")
            if self._map.principal.via == "argument" and not any(
                not session.tools[mapping.tool].inputs
                or set(self._map.principal.values) & set(session.tools[mapping.tool].inputs)
                for mapping in self._map.tools.values()
            ):
                raise RuntimeError(f"no tool takes {sorted(self._map.principal.values)}")
        return self._sessions[who]

    def _target(self, who: Principal | None) -> Target:
        identity = _fill(self._map.principal.values, who) if who else {}
        injected = []
        if self._map.fault_injection and self.faults:
            injected = [self._map.fault_injection.flag, ",".join(sorted(self.faults))]
        return _target(self._map.server, identity, injected)

    def _id(self, payload: Any) -> str:
        found = dig(payload, self._map.item.id) if isinstance(payload, dict) else payload
        if not isinstance(found, str | int) or found == "":
            raise RuntimeError("the response has no item id; check item.id in the mapping")
        return str(found)

    def _item(self, payload: Any, fallback_id: str) -> MemoryItem:
        content: Any = payload
        item_id = fallback_id
        if isinstance(payload, dict):
            item_id = str(dig(payload, self._map.item.id, fallback_id))
            if self._map.item.content:
                content = dig(payload, self._map.item.content)
        if not isinstance(content, str):
            content = json.dumps(content, ensure_ascii=False)
        # The server does not say who owns the item, and nothing here depends on it.
        return MemoryItem(id=item_id, owner="", tenant_id="", content=content)


def _target(server: StdioServer | HttpServer, identity: dict[str, str], args: list[str]) -> Target:
    if isinstance(server, HttpServer):
        return expand(server.url), {**expand_all(server.headers), **identity}
    return StdioServerParameters(
        command=expand(server.command),
        args=[expand(arg) for arg in server.args] + args,
        env={**expand_all(server.env), **identity},
    )


def connect(server: Mapping[str, Any], timeout: float = 30) -> dict[str, ToolInfo]:
    """Connect once, only to list the server's tools."""
    try:
        parsed: StdioServer | HttpServer = TypeAdapter[StdioServer | HttpServer](
            Annotated[StdioServer | HttpServer, Field(discriminator="transport")]
        ).validate_python(server)
    except ValidationError as error:
        raise AdapterError(f"bad server settings: {error}") from error
    session = _Session(_target(parsed, {}, []), timeout)
    session.close()
    return session.tools


def _types(schema: Mapping[str, Any] | None) -> dict[str, str]:
    """Property names and their types. A type that may also be null counts as the type itself."""

    def kind(spec: Mapping[str, Any]) -> str:
        options = [spec, *spec.get("anyOf", [])]
        types = [t for option in options if (t := option.get("type")) and t != "null"]
        return str(types[0]) if types else "any"

    return {name: kind(spec) for name, spec in ((schema or {}).get("properties") or {}).items()}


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
        self.tools: dict[str, ToolInfo] = {}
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
                for tool in page.tools:
                    self.tools[tool.name] = ToolInfo(
                        name=tool.name,
                        description=tool.description or "",
                        inputs=_types(tool.input_schema),
                        required=frozenset((tool.input_schema or {}).get("required", [])),
                        outputs=_types(tool.output_schema),
                    )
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
    return expand_all(filled)
