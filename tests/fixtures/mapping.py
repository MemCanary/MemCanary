"""Configs for the MCP adapter, built from the published example so that it stays correct."""

import sys
from pathlib import Path
from typing import Any

import yaml

from memcanary.adapters.base import Fault

ROOT = Path(__file__).parent.parent.parent
SERVER = Path(__file__).parent / "mcp_memory_server.py"


def example_config() -> dict[str, Any]:
    text = (ROOT / "examples" / "mcp-mapping.example.yaml").read_text(encoding="utf-8")
    config: dict[str, Any] = yaml.safe_load(text)
    return config


def stdio_config(*args: str) -> dict[str, Any]:
    """The example mapping, pointed at the test server."""
    return {
        **example_config(),
        "server": {
            "transport": "stdio",
            "command": sys.executable,
            "args": [str(SERVER), "--test-tools", *args],
            "restart_resets": True,
        },
        "fault_injection": {"flag": "--faults", "supported": [fault.value for fault in Fault]},
    }
