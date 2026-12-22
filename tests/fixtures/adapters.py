"""What the tests need to know about each adapter: what it requires, and how to configure it."""

import os
from typing import Any

import pytest
from fixtures.mapping import stdio_config

# Adapters for systems that we do not make leak. The baselines prove that the scenarios can fail.
STRICT_ONLY = {"governed", "http-agent", "zep", "letta", "cognee"}
MARKS: dict[str, Any] = {
    "mcp": pytest.mark.mcp,
    "chroma": pytest.mark.extra("chromadb"),
    "qdrant": pytest.mark.extra("qdrant_client"),
    "llamaindex": pytest.mark.extra("llama_index"),
    "letta": pytest.mark.letta,
    "pgvector": pytest.mark.pgvector,
    "pgvector-rls": pytest.mark.pgvector,
    **{name: pytest.mark.vendor(name) for name in ("langgraph", "mem0", "zep", "cognee")},
}
PGVECTOR = {"dsn": "${MEMCANARY_TEST_PGVECTOR_DSN}"}
CONFIGS: dict[str, dict[str, Any]] = {"mcp": stdio_config(), "pgvector": PGVECTOR}


def letta_config() -> dict[str, Any]:
    return {"base_url": os.environ["MEMCANARY_TEST_LETTA_URL"]}
