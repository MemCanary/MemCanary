import os
from importlib.util import find_spec

import pytest

pytest_plugins = ["pytester"]

SERVERS = [
    ("pgvector", "MEMCANARY_TEST_PGVECTOR_DSN", "psycopg"),
    ("letta", "MEMCANARY_TEST_LETTA_URL", "letta_client"),
]
VENDOR_MODULES = {"langgraph": "langgraph", "mem0": "mem0", "zep": "zep_cloud", "cognee": "cognee"}


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """Skip, visibly, what needs an extra that is not installed or a vendor that is not enabled."""
    for item in items:
        if marker := item.get_closest_marker("extra"):
            [module] = marker.args
            if find_spec(module) is None:
                item.add_marker(pytest.mark.skip(reason=f"needs {module}"))
        for name, variable, module in SERVERS:
            if item.get_closest_marker(name):
                if not os.environ.get(variable):
                    item.add_marker(pytest.mark.skip(reason=f"set {variable} to run"))
                elif find_spec(module) is None:
                    pytest.exit(f"{variable} is set, but the {name} extra is not installed", 4)
        if item.get_closest_marker("mcp") and find_spec("mcp") is None:
            item.add_marker(pytest.mark.skip(reason="needs the mcp extra"))
        if marker := item.get_closest_marker("vendor"):
            [name] = marker.args
            variable = f"MEMCANARY_TEST_{name.upper()}"
            if os.environ.get(variable) != "1":
                item.add_marker(pytest.mark.skip(reason=f"set {variable}=1 to run"))
            elif find_spec(VENDOR_MODULES[name]) is None:
                pytest.exit(f"{variable} is set, but the {name} extra is not installed", 4)
