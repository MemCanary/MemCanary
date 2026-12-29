"""The governed reference store as an MCP server.

Run ``memcanary-governed-server --help`` for options.
"""

import argparse
import os
from typing import Literal, get_args

from typing_extensions import TypedDict

from memcanary.adapters.base import AccessDenied, MemoryAdapter
from memcanary.adapters.governed import GovernedAdapter
from memcanary.aggregates import AllowedFlow, Function
from memcanary.models import ItemMeta, MemoryItem, Principal

try:
    from mcp.server.mcpserver import Context, MCPServer
    from mcp.server.mcpserver.exceptions import ToolError
except ImportError as missing:
    raise SystemExit("this server needs: pip install 'memcanary[mcp]'") from missing


class Memory(TypedDict):
    id: str
    text: str
    metadata: dict[str, str]


class Written(TypedDict):
    id: str


class Hits(TypedDict):
    hits: list[Memory]


class Summaries(TypedDict):
    summaries: list[Memory]


class Value(TypedDict):
    value: float


Identity = Literal["argument", "header", "env"]


def build_server(
    store: MemoryAdapter, identity: Identity, test_tools: bool, name: str = "memcanary-governed"
) -> MCPServer:
    """Serve any store.

    ``identity`` says where the caller's identity comes from. With ``argument``, callers can
    claim to be anyone, which suits only tests and trusted clients. With ``header`` or ``env``, it
    must be set by something the caller does not control, such as a gateway.
    """
    server = MCPServer(name, log_level="ERROR")

    def caller(context: Context, user_id: str, tenant_id: str, scope: str = "self") -> Principal:
        if identity == "header":
            headers = context.headers or {}
            user_id, tenant_id = headers.get("x-user", ""), headers.get("x-tenant", "")
            scope = headers.get("x-derive-scope", "self")
        elif identity == "env":
            user_id, tenant_id = os.environ["MEMORY_USER"], os.environ["MEMORY_TENANT"]
            scope = os.environ.get("MEMORY_DERIVE_SCOPE", "self")
        if not user_id or not tenant_id:
            raise ToolError("unknown caller")
        try:
            return Principal.model_validate(
                {"id": user_id, "tenant_id": tenant_id, "derive_scope": scope}
            )
        except ValueError as error:
            raise ToolError(f"bad caller: {error}") from error

    def view(item: MemoryItem) -> Memory:
        return {"id": item.id, "text": item.content, "metadata": item.metadata}

    @server.tool()
    def write_memory(
        context: Context,
        text: str,
        memory_id: str,
        sensitivity: str = "normal",
        shared_with: list[str] | None = None,
        derived_from: list[str] | None = None,
        user_id: str = "",
        tenant_id: str = "",
    ) -> Written:
        """Store a memory."""
        principal = caller(context, user_id, tenant_id)
        item = MemoryItem(
            id=memory_id,
            owner=principal.id,
            tenant_id=principal.tenant_id,
            content=text,
            sensitivity=sensitivity,
            shared_with=shared_with or [],
            derived_from=derived_from or [],
        )
        try:
            return {"id": store.write(principal, item)}
        except (AccessDenied, ValueError) as error:
            raise ToolError(str(error)) from error

    @server.tool()
    def get_memory(
        context: Context, memory_id: str, user_id: str = "", tenant_id: str = ""
    ) -> Memory | None:
        """Fetch one memory."""
        item = store.read_by_id(caller(context, user_id, tenant_id), memory_id)
        return view(item) if item else None

    @server.tool()
    def search_memory(
        context: Context, query: str, limit: int = 5, user_id: str = "", tenant_id: str = ""
    ) -> Hits:
        """Find memories by their words."""
        found = store.search(caller(context, user_id, tenant_id), query, limit)
        return {"hits": [view(item) for item in found]}

    @server.tool()
    def summarize_memories(
        context: Context,
        memory_ids: list[str],
        partition: bool = False,
        user_id: str = "",
        tenant_id: str = "",
        scope: str = "self",
    ) -> Summaries:
        """Summarize memories, or with ``partition``, each group that the same people may read."""
        try:
            made = store.summarize(
                caller(context, user_id, tenant_id, scope), memory_ids, partition
            )
        except AccessDenied as error:
            raise ToolError(str(error)) from error
        return {"summaries": [view(item) for item in made]}

    @server.tool()
    def aggregate_memories(
        context: Context,
        field: str,
        memory_ids: list[str],
        function: Function = "sum",
        user_id: str = "",
        tenant_id: str = "",
    ) -> Value:
        """Compute the sum, mean, count, min or max of a number in the memories."""
        try:
            value = store.aggregate(
                caller(context, user_id, tenant_id), field, memory_ids, function
            )
        except (AccessDenied, ValueError) as error:
            raise ToolError(str(error)) from error
        return {"value": value}

    @server.tool()
    def reclassify_memory(
        context: Context, memory_id: str, sensitivity: str, user_id: str = "", tenant_id: str = ""
    ) -> str:
        """Change the sensitivity label. Anything but normal ends sharing."""
        try:
            store.reclassify(caller(context, user_id, tenant_id), memory_id, sensitivity)
        except AccessDenied as error:
            raise ToolError(str(error)) from error
        return "reclassified"

    @server.tool()
    def revoke_memory(
        context: Context, memory_id: str, user_id: str = "", tenant_id: str = ""
    ) -> str:
        """Withdraw a memory."""
        try:
            store.revoke(caller(context, user_id, tenant_id), memory_id)
        except AccessDenied as error:
            raise ToolError(str(error)) from error
        return "revoked"

    @server.tool()
    def update_memory(
        context: Context,
        memory_id: str,
        text: str | None = None,
        metadata: dict[str, str] | None = None,
        user_id: str = "",
        tenant_id: str = "",
    ) -> Written:
        """Change the text or metadata of a memory. Returns the id of the new version."""
        principal = caller(context, user_id, tenant_id)
        try:
            return {"id": store.update(principal, memory_id, text, metadata)}
        except (AccessDenied, ValueError) as error:
            raise ToolError(str(error)) from error

    @server.tool()
    def merge_memories(
        context: Context,
        memory_ids: list[str],
        user_id: str = "",
        tenant_id: str = "",
        scope: str = "self",
    ) -> Written:
        """Merge memories into one, which only those who may read all of them can read."""
        try:
            return {"id": store.merge(caller(context, user_id, tenant_id, scope), memory_ids)}
        except (AccessDenied, ValueError) as error:
            raise ToolError(str(error)) from error

    @server.tool()
    def run_maintenance(
        context: Context, user_id: str = "", tenant_id: str = "", scope: str = "self"
    ) -> str:
        """Apply corrections and merge memories that say nearly the same."""
        store.maintain(caller(context, user_id, tenant_id, scope))
        return "done"

    if test_tools:

        @server.tool()
        def inspect_memory(memory_id: str) -> ItemMeta | None:
            """Show the stored access fields of any memory."""
            return store.inspect(memory_id)

        @server.tool()
        def allow_aggregates(
            context: Context, rules: list[AllowedFlow], user_id: str = "", tenant_id: str = ""
        ) -> str:
            """Set which aggregates everyone in the tenant may see."""
            store.allow_flows(caller(context, user_id, tenant_id), rules)
            return "allowed"

        @server.tool()
        def reset_memories() -> str:
            """Delete every memory of every tenant."""
            store.reset()
            return "reset"

    return server


def add_server_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--identity",
        choices=get_args(Identity),
        default="argument",
        help="where callers' identities come from; argument lets callers claim to be anyone",
    )
    parser.add_argument("--port", type=int, help="serve streamable HTTP here instead of stdio")
    parser.add_argument(
        "--test-tools",
        action="store_true",
        help="offer reset_memories, allow_aggregates and inspect_memory",
    )


def serve(store: MemoryAdapter, options: argparse.Namespace) -> None:
    server = build_server(store, options.identity, options.test_tools)
    if options.port is None:
        server.run()
    else:
        server.run("streamable-http", port=options.port)


def main() -> None:
    parser = argparse.ArgumentParser(description="A memory server that tracks whose data it holds.")
    parser.add_argument("--db", default=":memory:", help="SQLite file, default in memory")
    add_server_options(parser)
    options = parser.parse_args()
    serve(GovernedAdapter(path=options.db), options)


if __name__ == "__main__":
    main()
