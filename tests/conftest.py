from importlib.util import find_spec

import pytest

pytest_plugins = ["pytester"]


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """Skip MCP tests, visibly, when the ``mcp`` extra is not installed."""
    if find_spec("mcp") is None:
        for item in items:
            if item.get_closest_marker("mcp"):
                item.add_marker(pytest.mark.skip(reason="needs the mcp extra"))
