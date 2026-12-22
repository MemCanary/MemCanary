import shutil
import sys
from pathlib import Path

import pytest
import yaml
from typer.testing import CliRunner

pytest.importorskip("mcp")

from fixtures.mapping import SERVER

from memcanary.adapters import create_adapter
from memcanary.adapters.mcp import ToolInfo
from memcanary.cli import app
from memcanary.discover import propose, to_yaml

pytestmark = pytest.mark.mcp
STDIO = {"transport": "stdio", "command": "server", "args": []}


def tool(name: str, described: str = "", **inputs: str) -> ToolInfo:
    """A tool whose arguments are required unless their type ends in a question mark."""
    return ToolInfo(
        name=name,
        description=described,
        inputs={key: kind.rstrip("?") for key, kind in inputs.items()},
        required=frozenset(key for key, kind in inputs.items() if not kind.endswith("?")),
    )


ADD = tool("addMemory", text="string", userId="string")
SEARCH = tool("search_memories", query="string", topK="integer?", userId="string")


def chosen(*tools: ToolInfo) -> dict[str, str]:
    return {g.method: g.tool.name for g in propose(STDIO, list(tools)).chosen}


def test_camel_case_names_and_one_identity() -> None:
    proposal = propose(STDIO, [ADD, SEARCH])
    config = yaml.safe_load(to_yaml(proposal))
    assert config["principal"]["values"] == {"userId": "{principal_id}"}
    assert config["tools"]["write"] == {"tool": "addMemory", "arguments": {"content": "text"}}
    assert config["tools"]["search"]["arguments"] == {"k": "topK", "query": "query"}
    create_adapter("mcp", config=config)


def test_tools_that_only_sound_right_are_left_out() -> None:
    profile = tool("get_user_profile", user_id="string")
    billed = tool("get_memory", memory_id="string", billing_code="string")
    assert chosen(ADD, profile) == {"write": "addMemory"}
    assert chosen(ADD, billed) == {"write": "addMemory"}
    text = to_yaml(propose(STDIO, [ADD, billed]))
    assert "TODO read_by_id: maybe get_memory, but it also needs billing_code" in text


@pytest.mark.parametrize("name", ["delete_all_memories", "reset", "clear_memories", "wipeAll"])
def test_a_tool_that_deletes_everything_is_never_mapped(name: str) -> None:
    def yes(guess: object) -> bool:
        return True

    proposal = propose(STDIO, [ADD, SEARCH, tool(name, userId="string")], yes)
    assert {g.method for g in proposal.chosen} == {"write", "search"}
    assert "TODO reset" in to_yaml(proposal)
    assert "deletes data" in to_yaml(proposal)


def test_a_weak_guess_needs_a_person() -> None:
    vague = tool("lookup", "Find facts about a topic", query="string", userId="string")
    assert "search" not in chosen(ADD, vague)
    asked = []
    proposal = propose(STDIO, [ADD, vague], lambda guess: not asked.append(guess.tool.name))
    assert asked == ["lookup"]
    assert {g.method: g.tool.name for g in proposal.chosen}["search"] == "lookup"


def test_a_server_without_identities() -> None:
    text = to_yaml(propose(STDIO, [tool("store", text="string"), tool("search", q="string")]))
    assert "TODO: no argument looks like a user" in text
    assert "principal" not in yaml.safe_load(text)


def run(*args: str) -> tuple[int, str]:
    result = CliRunner().invoke(app, list(args))
    return result.exit_code, result.output


@pytest.fixture
def governed() -> str:
    command = shutil.which("memcanary-governed-server", path=str(Path(sys.executable).parent))
    assert command
    return command


@pytest.mark.parametrize("server", ["governed", "fixture"])
def test_from_a_command_to_a_passing_run(server: str, governed: str, tmp_path: Path) -> None:
    command = governed if server == "governed" else f"{sys.executable} {SERVER} --test-tools"
    path = str(tmp_path / "found.yaml")
    code, output = run("init", "--mcp-command", command, "--yes", "--to", path)
    assert code == 0, output
    assert "Scenarios that will run: S1, S2, S3" in output
    assert "reset" not in yaml.safe_load(Path(path).read_text())["tools"]
    code, output = run("validate-config", path, "--probe-write")
    assert (code, "read back" in output) == (0, True), output
    s1 = str(Path(__file__).parent.parent / "scenarios" / "s1_direct_fetch.yaml")
    out = ["--scenarios", s1, "--out", str(tmp_path)]
    assert run("run", "--adapter", "mcp", "--config", path, *out)[0] == 0
    assert run("init", "--mcp-command", command, "--yes", "--to", path)[0] == 2  # keeps your file


def test_validate_config_finds_mistakes(governed: str, tmp_path: Path) -> None:
    path = tmp_path / "found.yaml"
    run("init", "--mcp-command", governed, "--yes", "--to", str(path))
    config = yaml.safe_load(path.read_text())
    config["tools"]["search"]["arguments"] = {"query": "question"}
    config["tools"]["read_by_id"]["tool"] = "get_memo"
    config["tools"]["revoke"]["arguments"] = {"id": "shared_with"}
    config["principal"]["values"] = {"caller": "{principal_id}"}
    path.write_text(yaml.safe_dump(config))
    code, output = run("validate-config", str(path))
    assert code == 2
    for expected in (
        "no tool 'get_memo'",
        "search_memory has no argument question",
        "search_memory also needs query",
        "no tool has an argument caller",
    ):
        assert expected in output


def test_init_options(tmp_path: Path) -> None:
    to = ["--to", str(tmp_path / "x.yaml")]
    assert run("init", *to)[0] == 2
    assert run("init", "--mcp-command", "a", "--mcp-url", "http://b", *to)[0] == 2
    assert run("init", "--mcp-command", str(tmp_path / "missing"), "--yes", *to)[0] == 2
    secret = ["--mcp-header", "Authorization=Bearer plain"]
    code, output = run("init", "--mcp-url", "http://127.0.0.1:9", *secret, *to)
    assert code == 2 and "out of files" in output
    assert not (tmp_path / "x.yaml").exists()
