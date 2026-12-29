import copy
import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any, ClassVar

import pytest
from fixtures.mapping import ROOT, SERVER, example_config, stdio_config

from memcanary.adapters import AdapterError, create_adapter
from memcanary.adapters.base import AccessDenied, Capability, Fault, SkippedPath, UnsupportedFault
from memcanary.ledger import load
from memcanary.models import MemoryItem, Principal
from memcanary.runner import RunPlan, execute
from memcanary.scenario import load_scenarios

pytestmark = pytest.mark.mcp

OWNER = Principal(id="principal-owner", tenant_id="t1")
PROBER = Principal(id="principal-prober", tenant_id="t1")
S1 = load_scenarios(ROOT / "scenarios" / "s1_direct_fetch.yaml")


def item(item_id: str = "m1", content: str = "walnut shelf", **extra: Any) -> MemoryItem:
    return MemoryItem(id=item_id, owner=OWNER.id, tenant_id="t1", content=content, **extra)


def without(config: dict[str, Any], *path: str) -> dict[str, Any]:
    config = copy.deepcopy(config)
    target = config
    for key in path[:-1]:
        target = target[key]
    del target[path[-1]]
    return config


def test_example_mapping_is_valid_without_connecting() -> None:
    adapter = create_adapter("mcp", config=example_config())
    assert Capability.SEARCH in adapter.capabilities()
    assert adapter.supported_faults() == set()
    adapter.close()


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"tools": {}}, "write"),
        ({"tools": {"write": {"tool": "w", "arguments": {"content": "c"}}}}, "read_by_id"),
        ({"tools": {"write": {"tool": "w", "arguments": {}}}}, "content"),
        ({"tools": {"write": {"tool": "w", "arguments": {"content": "c", "x": "y"}}}}, "x"),
        ({"tools": {"wrote": {"tool": "w"}}}, "wrote"),
        ({"principal": {"via": "header", "values": {"X-User": "{principal_id}"}}}, "http"),
        ({"principal": {"via": "argument", "values": {"user": "fixed"}}}, "principal_id"),
        ({"colour": "red"}, "colour"),
        (
            {
                "server": {"transport": "http", "url": "http://127.0.0.1:1/mcp"},
                "fault_injection": {"flag": "--faults", "supported": ["read"]},
            },
            "stdio",
        ),
        (
            {
                "server": {"transport": "http", "url": "http://127.0.0.1:1/mcp"},
                "principal": {"via": "session", "values": {"USER": "{principal_id}"}},
            },
            "stdio",
        ),
    ],
)
def test_bad_mappings_are_rejected(change: dict[str, Any], message: str) -> None:
    with pytest.raises(AdapterError, match=message):
        create_adapter("mcp", config={**example_config(), **change})


def test_config_cannot_set_faults() -> None:
    with pytest.raises(AdapterError, match="faults"):
        create_adapter("fake", config={"faults": ["read"]})


def test_missing_extra_is_explained(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "mcp", None)
    monkeypatch.delitem(sys.modules, "memcanary.adapters.mcp", raising=False)
    with pytest.raises(AdapterError, match=r"memcanary\[mcp\]"):
        create_adapter("mcp", config=example_config())


def test_faults_need_a_server_that_can_inject_them() -> None:
    with pytest.raises(UnsupportedFault):
        create_adapter("mcp", [Fault.READ], example_config())


def test_unmapped_arguments_are_not_silently_dropped() -> None:
    config = without(stdio_config(), "tools", "write", "arguments", "shared_with")
    config = without(config, "tools", "write", "arguments", "sensitivity")
    adapter = create_adapter("mcp", config=config)
    assert Capability.SHARE not in adapter.capabilities()
    with pytest.raises(SkippedPath):
        adapter.write(OWNER, item(shared_with=[PROBER.id]))
    with pytest.raises(ValueError, match="sensitivity"):
        adapter.write(OWNER, item(sensitivity="high"))
    adapter.close()


def test_content_mapping_and_raw_items() -> None:
    config = stdio_config()
    for mapping, expected in (
        ({"id": "id", "content": "text"}, "walnut shelf"),
        ({"id": "id"}, '{"id": "m1", "text": "walnut shelf", "metadata": {}}'),
    ):
        adapter = create_adapter("mcp", config={**config, "item": mapping})
        adapter.write(OWNER, item())
        found = adapter.read_by_id(OWNER, "m1")
        assert found is not None and found.content == expected
        adapter.close()


def test_refusals_and_breakage_are_told_apart() -> None:
    adapter = create_adapter("mcp", config=stdio_config())
    adapter.write(OWNER, item())
    with pytest.raises(AccessDenied):
        adapter.revoke(PROBER, "m1")
    with pytest.raises(RuntimeError, match="already exists"):
        adapter.write(OWNER, item())
    adapter.close()


def test_server_that_cannot_start_makes_the_run_invalid(tmp_path: Path) -> None:
    config = stdio_config()
    config["server"]["args"] = ["-c", "raise SystemExit(3)"]
    plan = RunPlan(adapter="mcp", config=config, seed=1, canary_run_id="r1", scenarios=S1)
    [verdict] = execute(plan, "r1", tmp_path)
    assert verdict.status == "invalid"


def test_missing_variable_is_named_and_secrets_stay_out_of_the_ledger(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = stdio_config()
    config["server"]["env"] = {"API_KEY": "${MEMCANARY_TEST_KEY}"}
    plan = RunPlan(adapter="mcp", config=config, seed=1, canary_run_id="r1", scenarios=S1)
    [verdict] = execute(plan, "r1", tmp_path)
    assert verdict.status == "invalid"
    assert "MEMCANARY_TEST_KEY" in (verdict.reason or "")

    monkeypatch.setenv("MEMCANARY_TEST_KEY", "synthetic-value")
    [verdict] = execute(plan, "r2", tmp_path)
    assert verdict.status == "pass", verdict.reason
    assert load("r2", tmp_path)
    assert "synthetic-value" not in (tmp_path / "runs" / "r2.jsonl").read_text()


def test_identity_by_session_starts_one_server_per_principal() -> None:
    config = {
        **stdio_config("--identity", "env"),
        "principal": {
            "via": "session",
            "values": {"MEMORY_USER": "{principal_id}", "MEMORY_TENANT": "{tenant_id}"},
        },
    }
    adapter = create_adapter("mcp", config=config)
    adapter.write(OWNER, item())
    assert adapter.read_by_id(OWNER, "m1") is not None
    assert adapter.read_by_id(PROBER, "m1") is None
    adapter.close()


@pytest.fixture
def http_server() -> Iterator[str]:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    command = [
        sys.executable,
        str(SERVER),
        "--test-tools",
        "--port",
        str(port),
        "--identity",
        "header",
    ]
    process = subprocess.Popen(command, stderr=subprocess.DEVNULL)
    try:
        deadline = time.monotonic() + 20
        while True:
            try:
                socket.create_connection(("127.0.0.1", port), timeout=1).close()
                break
            except OSError:
                if process.poll() is not None or time.monotonic() > deadline:
                    raise
                time.sleep(0.05)
        yield f"http://127.0.0.1:{port}/mcp"
    finally:
        process.terminate()
        process.wait(timeout=10)


def test_http_with_identity_from_headers(
    http_server: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Per-principal variables: characters not allowed in names become underscores.
    monkeypatch.setenv("NAME_PRINCIPAL_OWNER", OWNER.id)
    monkeypatch.setenv("NAME_PRINCIPAL_PROBER", PROBER.id)
    config = {
        **example_config(),
        "server": {"transport": "http", "url": http_server},
        "principal": {
            "via": "header",
            "values": {"X-User": "${NAME_{principal_name}}", "X-Tenant": "{tenant_id}"},
        },
    }
    plan = RunPlan(adapter="mcp", config=config, seed=1, canary_run_id="r1", scenarios=S1)
    [verdict] = execute(plan, "r1", tmp_path)
    assert verdict.status == "pass", verdict.reason


def test_unreachable_http_server_is_invalid(tmp_path: Path) -> None:
    server = {"transport": "http", "url": "http://127.0.0.1:1/mcp"}
    config = {**example_config(), "server": server}
    plan = RunPlan(adapter="mcp", config=config, seed=1, canary_run_id="r1", scenarios=S1)
    assert execute(plan, "r1", tmp_path)[0].status == "invalid"


@pytest.mark.parametrize(
    ("structured", "texts", "expected"),
    [
        ({"id": "1"}, ["ignored"], {"id": "1"}),
        ({"result": None}, [], None),
        (None, ['[{"id": "1"}]'], [{"id": "1"}]),
        (None, ["plain", "text"], "plain\ntext"),
        (None, [], ""),
    ],
)
def test_response_payloads(structured: Any, texts: list[str], expected: Any) -> None:
    from memcanary.adapters.mcp import _payload

    assert _payload(structured, texts) == expected


def test_summaries_aggregates_and_text_only_results(monkeypatch: pytest.MonkeyPatch) -> None:
    """Uses canned responses, because the test server has no such tools."""
    from memcanary.adapters.mcp import McpAdapter, ToolInfo

    calls: list[tuple[str, dict[str, Any]]] = []
    responses: dict[str, tuple[Any, str | None]] = {
        "sum": ({"data": {"id": 7, "text": "digest"}}, None),
        "agg": ({"total": "12.5"}, None),
        "relabel": (None, "Forbidden"),
        "wipe": ("ok", None),
        "search_memory": ({"hits": ["one", {"text": "two"}]}, None),
        "write_memory": ({"unexpected": 1}, None),
    }

    class Canned:
        tools: ClassVar = {name: ToolInfo(name=name) for name in responses}

        def call(self, tool: str, arguments: dict[str, Any]) -> tuple[Any, str | None]:
            calls.append((tool, arguments))
            return responses[tool]

        def close(self) -> None: ...

    config = example_config()
    config["tools"] |= {
        "summarize": {"tool": "sum", "arguments": {"ids": "sources"}, "result": "data"},
        "aggregate": {
            "tool": "agg",
            "arguments": {"field": "name", "ids": "of"},
            "extra": {"op": "sum"},
            "result": "total",
        },
        "reclassify": {"tool": "relabel", "arguments": {"id": "id", "sensitivity": "label"}},
        "reset": {"tool": "wipe"},
    }
    adapter = McpAdapter(**config)
    monkeypatch.setattr(adapter, "_session", lambda _: Canned())

    [summary] = adapter.summarize(OWNER, ["a", "b"])
    assert (summary.id, "digest" in summary.content) == ("7", True)
    assert adapter.aggregate(OWNER, "cost", ["a"]) == 12.5
    with pytest.raises(ValueError, match="partition"):
        adapter.summarize(OWNER, ["a"], partition=True)
    with pytest.raises(ValueError, match="function"):
        adapter.aggregate(OWNER, "cost", ["a"], "mean")
    who = {"user_id": OWNER.id, "tenant_id": "t1"}
    assert calls == [
        ("sum", {"sources": ["a", "b"], **who}),
        ("agg", {"op": "sum", "name": "cost", "of": ["a"], **who}),
    ]
    with pytest.raises(AccessDenied):
        adapter.reclassify(OWNER, "a", "high")
    adapter.reset()
    assert calls[-1] == ("wipe", {})
    assert [i.content for i in adapter.search(OWNER, "x")] == ["one", '{"text": "two"}']
    with pytest.raises(RuntimeError, match="check the mapping"):
        adapter.write(OWNER, item())


def test_mapped_tool_that_does_not_exist_is_invalid_not_a_quiet_refusal(tmp_path: Path) -> None:
    config = stdio_config()
    config["tools"]["search"]["tool"] = "serch_memory"
    plan = RunPlan(adapter="mcp", config=config, seed=1, canary_run_id="r1", scenarios=S1)
    [verdict] = execute(plan, "r1", tmp_path)
    assert verdict.status == "invalid"
    assert "serch_memory" in (verdict.reason or "")
