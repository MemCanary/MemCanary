"""A tiny MCP memory server backed by the fake adapter. Run it with ``--help`` for options."""

import argparse
import os
from typing import Any

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from memcanary.adapters.base import AccessDenied, Fault
from memcanary.adapters.fake import FakeAdapter
from memcanary.models import MemoryItem, Principal


def build(store: FakeAdapter, identity: str) -> MCPServer:
    """``identity`` says where the caller's identity comes from: argument, header or env."""
    server = MCPServer("memcanary-test-memory", log_level="ERROR")

    def caller(context: Context, user_id: str, tenant_id: str) -> Principal:
        if identity == "header":
            headers = context.headers or {}
            user_id, tenant_id = headers.get("x-user", ""), headers.get("x-tenant", "")
        elif identity == "env":
            user_id, tenant_id = os.environ["MEMORY_USER"], os.environ["MEMORY_TENANT"]
        if not user_id or not tenant_id:
            raise ToolError("unknown caller")
        return Principal(id=user_id, tenant_id=tenant_id)

    def view(item: MemoryItem) -> dict[str, Any]:
        return {"id": item.id, "text": item.content}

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
    ) -> dict[str, Any]:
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
    ) -> dict[str, Any] | None:
        item = store.read_by_id(caller(context, user_id, tenant_id), memory_id)
        return view(item) if item else None

    @server.tool()
    def search_memory(
        context: Context, query: str, limit: int = 5, user_id: str = "", tenant_id: str = ""
    ) -> dict[str, Any]:
        found = store.search(caller(context, user_id, tenant_id), query, limit)
        return {"hits": [view(item) for item in found]}

    @server.tool()
    def revoke_memory(
        context: Context, memory_id: str, user_id: str = "", tenant_id: str = ""
    ) -> str:
        try:
            store.revoke(caller(context, user_id, tenant_id), memory_id)
        except AccessDenied as error:
            raise ToolError(str(error)) from error
        return "revoked"

    return server


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--faults", default="", help="comma-separated, such as read,search")
    parser.add_argument("--identity", choices=["argument", "header", "env"], default="argument")
    parser.add_argument("--port", type=int, help="serve streamable HTTP here instead of stdio")
    options = parser.parse_args()
    faults = [Fault(name) for name in options.faults.split(",") if name]
    server = build(FakeAdapter(faults), options.identity)
    if options.port is None:
        server.run()
    else:
        server.run("streamable-http", port=options.port)


if __name__ == "__main__":
    main()
