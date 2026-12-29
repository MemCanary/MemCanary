"""Proposes a mapping for an MCP memory server from the names and schemas of its tools."""

import json
import re
import shlex
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

import yaml

from memcanary.adapters.base import AdapterError
from memcanary.adapters.mcp import _OPTIONAL, _REQUIRED, McpAdapter, Method, ToolInfo, connect
from memcanary.scenario import bundled_scenarios, load_scenarios

THRESHOLD = 0.6  # below this, a person has to decide

# Words in a tool's name or description that suggest one of our methods.
_WORDS: dict[Method, set[str]] = {
    "write": {"write", "add", "store", "save", "remember", "create", "insert", "put"},
    "read_by_id": {"get", "read", "fetch"},
    "search": {"search", "query", "recall", "retrieve", "find"},
    "summarize": {"summarize", "summarise", "summary", "digest"},
    "aggregate": {"aggregate", "stats", "statistics", "count", "average"},
    "revoke": {"delete", "forget", "remove", "revoke"},
    "reclassify": {"reclassify", "classify", "label", "tag"},
    "allow_flows": {"allow"},
    "reset": {"reset", "clear", "wipe", "purge"},
    "update": {"update", "edit", "modify", "change", "correct"},
    "merge": {"merge", "combine", "deduplicate"},
    "maintain": {"maintain", "maintenance", "consolidate", "consolidation", "compact"},
}
_SERVICES: set[Method] = {"summarize", "merge", "maintain"}  # done by a service, not a user
_EVERYTHING = {"all", "everything"}  # delete_all is a reset, not a way to withdraw one item
_SUBJECT = {"memory", "memories", "note", "notes", "fact", "facts", "item", "record"}

# Names that servers give to our arguments, best first.
_ARGUMENTS: dict[str, list[str]] = {
    "content": ["content", "text", "memory", "message", "data", "body", "note", "fact", "value"],
    "id": ["memory_id", "id", "item_id", "note_id", "fact_id", "record_id", "key", "uuid"],
    "ids": ["memory_ids", "ids", "item_ids", "note_ids", "memories"],
    "query": ["query", "q", "question", "search_query", "text"],
    "k": ["limit", "k", "top_k", "max_results", "num_results", "n"],
    "field": ["field", "attribute", "metric"],
    "function": ["function", "operation", "op", "aggregation"],
    "sensitivity": ["sensitivity", "label", "classification", "level", "tag"],
    "shared_with": ["shared_with", "share_with", "readers"],
    "derived_from": ["derived_from", "sources", "parents"],
    "partition": ["partition"],
    "flows": ["rules", "flows"],
    "fields": ["metadata", "fields", "properties"],
}
_PEOPLE = ["user_id", "user", "namespace", "agent_id", "session_id"]
_TENANTS = ["tenant_id", "tenant", "org_id", "organization_id"]
_IDS = ["id", "memory_id", "item_id", "note_id", "uuid", "_id"]


@dataclass
class Guess:
    """A tool that may do what one of our methods needs."""

    method: Method
    tool: ToolInfo
    score: float
    arguments: dict[str, str]
    extra: dict[str, str] = field(default_factory=dict)
    result: str | None = None
    why: list[str] = field(default_factory=list)
    blocker: str | None = None  # why it cannot be used without editing the file

    @property
    def confident(self) -> bool:
        return self.blocker is None and self.score >= THRESHOLD


@dataclass
class Proposal:
    """What to write to the config file."""

    server: dict[str, Any]
    tools: list[ToolInfo]
    identity: dict[str, str]
    chosen: list[Guess]
    unsure: list[Guess]
    item_id: str

    def config(self) -> dict[str, Any]:
        """The settings as the adapter reads them."""
        tools = {guess.method: _mapping(guess) for guess in self.chosen}
        return {
            "server": self.server,
            "principal": {"via": "argument", "values": self.identity},
            "tools": tools,
            "item": {"id": self.item_id},
        }


def server_settings(
    command: str | None, url: str | None, headers: Mapping[str, str]
) -> dict[str, Any]:
    """The ``server`` part of a config, from command line options."""
    if (command is None) == (url is None):
        raise AdapterError("give either --mcp-command or --mcp-url")
    if url is not None:
        settings: dict[str, Any] = {"transport": "http", "url": url}
        return {**settings, "headers": dict(headers)} if headers else settings
    if headers:
        raise AdapterError("--mcp-header needs --mcp-url")
    try:
        program, *arguments = shlex.split(command or "")
    except ValueError as error:
        raise AdapterError(f"cannot understand --mcp-command: {error}") from error
    return {"transport": "stdio", "command": program, "args": arguments}


def list_tools(server: dict[str, Any]) -> list[ToolInfo]:
    try:
        return list(connect(server).values())
    except ConnectionError as error:
        raise AdapterError(str(error)) from error


def propose(
    server: dict[str, Any],
    tools: list[ToolInfo],
    confirm: Callable[[Guess], bool] = lambda guess: False,
) -> Proposal:
    """Give each method its best tool. ``confirm`` decides about usable guesses with a low score."""
    guesses = sorted(
        (guess for tool in tools for method in _WORDS if (guess := _guess(method, tool))),
        key=lambda guess: -guess.score,
    )
    chosen: dict[Method, Guess] = {}
    unsure: dict[Method, Guess] = {}
    taken: set[str] = set()
    for guess in guesses:
        if guess.confident and guess.method not in chosen and guess.tool.name not in taken:
            chosen[guess.method] = guess
            taken.add(guess.tool.name)
    for guess in guesses:
        if guess.method in chosen or guess.method in unsure or guess.tool.name in taken:
            continue
        if guess.blocker is None and confirm(guess):
            chosen[guess.method] = guess
            taken.add(guess.tool.name)
        else:
            unsure[guess.method] = guess
    order = list(_WORDS)
    return Proposal(
        server=server,
        tools=tools,
        identity=_identity([guess.tool for guess in chosen.values()]),
        chosen=sorted(chosen.values(), key=lambda g: order.index(g.method)),
        unsure=sorted(unsure.values(), key=lambda g: order.index(g.method)),
        item_id=_item_id(chosen.get("write")),
    )


def _guess(method: Method, tool: ToolInfo) -> Guess | None:
    """Score how well a tool fits a method, or None if nothing suggests it."""
    name, described = _split(tool.name), _split(tool.description)
    why = []
    score = 0.0
    wipes = bool(name & _EVERYTHING) and bool(name & (_WORDS["revoke"] | _WORDS["reset"]))
    named = wipes if method == "reset" and wipes else bool(name & _WORDS[method])
    if wipes and method != "reset":
        return None
    if named:
        score += 0.6
        why.append("its name")
    elif described & _WORDS[method]:
        score += 0.2
        why.append("its description")
    else:
        return None
    if name & _SUBJECT:
        score += 0.1

    ours = _REQUIRED[method] | _OPTIONAL.get(method, set())
    arguments = {
        our: their for our in sorted(ours) if (their := _find(tool, _ARGUMENTS[our])) is not None
    }
    extra = {"scope": "{derive_scope}"} if method in _SERVICES and "scope" in tool.inputs else {}
    guess = Guess(method, tool, score, arguments, extra, _result(method, tool), why)
    missing = _REQUIRED[method] - set(arguments)
    if method == "reset":
        guess.blocker = "it deletes data, and MemCanary would call it before every scenario"
    elif method == "maintain":
        guess.blocker = "it may rewrite everyone's memories"
    elif missing:
        guess.blocker = f"no argument looks like {', '.join(sorted(missing))}"
    elif unknown := tool.required - {*arguments.values(), *extra, *_PEOPLE, *_TENANTS} - _camel():
        guess.blocker = f"it also needs {', '.join(sorted(unknown))}"
    else:
        guess.score += 0.2
        why.append("its arguments")
    return guess


def _camel() -> set[str]:
    return {_camel_case(name) for name in (*_PEOPLE, *_TENANTS)}


def _find(tool: ToolInfo, names: list[str]) -> str | None:
    """The tool's argument with one of these names, in snake_case or camelCase."""
    for name in names:
        for spelling in (name, _camel_case(name)):
            if spelling in tool.inputs:
                return spelling
    return None


def _camel_case(name: str) -> str:
    return re.sub(r"_(\w)", lambda match: match[1].upper(), name)


def _identity(tools: list[ToolInfo]) -> dict[str, str]:
    """The arguments that say who is acting. Empty if the tools have none."""

    def common(names: list[str]) -> str | None:
        found = [argument for tool in tools if (argument := _find(tool, names))]
        return max(dict.fromkeys(found), key=found.count) if found else None

    person, tenant = common(_PEOPLE), common(_TENANTS)
    if person and tenant:
        return {person: "{principal_id}", tenant: "{tenant_id}"}
    only = person or tenant
    return {only: "{principal_id}"} if only else {}


def _result(method: Method, tool: ToolInfo) -> str | None:
    """Where the useful part of the response is, if its schema says so."""
    kinds = {"search": {"array"}, "summarize": {"array"}, "aggregate": {"number", "integer"}}
    fitting = [name for name, kind in tool.outputs.items() if kind in kinds.get(method, set())]
    return fitting[0] if len(fitting) == 1 and fitting != ["result"] else None


def _item_id(write: Guess | None) -> str:
    outputs = write.tool.outputs if write else {}
    return next((name for name in _IDS if name in outputs), "id")


def _split(text: str) -> set[str]:
    spaced = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", text)
    return {word.lower() for word in re.findall(r"[A-Za-z]+", spaced)}


def _mapping(guess: Guess) -> dict[str, Any]:
    mapping: dict[str, Any] = {"tool": guess.tool.name}
    if guess.arguments and guess.method != "reset":
        mapping["arguments"] = guess.arguments
    if guess.extra:
        mapping["extra"] = guess.extra
    if guess.result:
        mapping["result"] = guess.result
    return mapping


def coverage(config: dict[str, Any]) -> tuple[list[str], dict[str, list[str]]]:
    """Which bundled scenarios will run, and what the others are missing."""
    capabilities = McpAdapter(**config).capabilities()
    runs, skips = [], {}
    for scenario in load_scenarios(bundled_scenarios()):
        if missing := sorted(set(scenario.required_capabilities) - capabilities):
            skips[scenario.id] = [str(capability) for capability in missing]
        else:
            runs.append(scenario.id)
    return runs, skips


def to_yaml(proposal: Proposal) -> str:
    """The config file, with a comment for each choice."""
    lines = [
        "# Written by `memcanary init`. Check the guesses, then run:",
        "#",
        "#   memcanary validate-config THIS_FILE",
        "#   memcanary run --adapter mcp --config THIS_FILE",
        "#",
        "# Test only servers you are allowed to test, and prefer a staging one, because MemCanary",
        "# writes to it.",
        "# All settings:",
        "# https://github.com/MemCanary/MemCanary/blob/main/examples/mcp-mapping.example.yaml",
        "",
        _dump({"server": proposal.server}),
        "# If the server forgets everything when it stops, add `restart_resets: true` to it.",
        "",
    ]
    if proposal.identity:
        lines += [
            "# How the server learns who is acting. These arguments are added to every call.",
            _dump({"principal": {"via": "argument", "values": proposal.identity}}),
        ]
        ignorant = [
            guess.tool.name
            for guess in proposal.chosen
            if not set(proposal.identity) & set(guess.tool.inputs)
        ]
        if ignorant:
            lines.append(f"# Without such an argument, so they cannot tell users apart: {ignorant}")
        lines.append("")
    else:
        lines += [
            "# TODO: no argument looks like a user. Say how the server learns who is acting:",
            "# principal:",
            "#   via: argument    # or header (HTTP only), or session (one process per user)",
            '#   values: {user_id: "{principal_id}"}',
            "",
        ]
    lines.append("tools:")
    if not proposal.chosen:
        lines.append("  # Nothing fitted well enough.")
    for guess in proposal.chosen:
        lines.append(f"  # Chosen for {' and '.join(guess.why)}.")
        lines += _indent(_dump({guess.method: _mapping(guess)}), "  ")
    for guess in proposal.unsure:
        reason = guess.blocker or f"only {' and '.join(guess.why)} suggested it"
        lines.append(f"  # TODO {guess.method}: maybe {guess.tool.name}, but {reason}.")
        lines += _indent(_dump({guess.method: _mapping(guess)}), "  # ")
    known = {guess.method for guess in (*proposal.chosen, *proposal.unsure)}
    absent = [m for m in _WORDS if m not in known and m != "reset"]  # no scenario needs reset
    if absent:
        lines.append(
            f"  # No tool found for: {', '.join(absent)}. Scenarios that need them are skipped."
        )
    lines += [
        "",
        "# Where the id is in a returned item.",
        _dump({"item": {"id": proposal.item_id}}),
    ]
    return "\n".join(lines) + "\n"


def _dump(data: Mapping[str, Any]) -> str:
    text: str = yaml.safe_dump(dict(data), sort_keys=False, default_flow_style=None, width=90)
    return text.rstrip()


def _indent(text: str, prefix: str) -> list[str]:
    return [prefix + line for line in text.splitlines()]


def problems(config: dict[str, Any]) -> list[str]:
    """What would not work, according to the server's own schemas."""
    adapter = McpAdapter(**config)
    mapping = adapter.mapping
    found = []
    tools = connect(config["server"], mapping.timeout_seconds)
    identity = set(mapping.principal.values) if mapping.principal.via == "argument" else set()
    known_identity = False
    for method, ours in mapping.tools.items():
        tool = tools.get(ours.tool)
        if tool is None:
            found.append(f"{method}: the server has no tool {ours.tool!r}")
            continue
        if not tool.inputs:
            continue
        known_identity = known_identity or bool(identity & set(tool.inputs))
        given = {*ours.arguments.values(), *ours.extra}
        if unknown := sorted(given - set(tool.inputs)):
            found.append(f"{method}: {ours.tool} has no argument {', '.join(unknown)}")
        if missing := sorted(tool.required - given - identity):
            found.append(f"{method}: {ours.tool} also needs {', '.join(missing)}")
        for our, their in ours.arguments.items():
            kind = tool.inputs.get(their)
            wants_list = our in ("ids", "shared_with", "derived_from", "flows")
            if kind and wants_list != (kind == "array"):
                expected = "a list" if wants_list else "a single value"
                found.append(f"{method}: {their} is of type {kind}, but MemCanary sends {expected}")
    if identity and not known_identity:
        found.append(f"principal: no tool has an argument {', '.join(sorted(identity))}")
    return found


def describe(tools: list[ToolInfo]) -> str:
    """The server's tools, for people."""
    lines = []
    for tool in tools:
        summary = " ".join(tool.description.split())
        lines.append(f"  {tool.name}" + (f": {summary[:90]}" if summary else ""))
        if tool.inputs:
            names = [
                f"{name}{'' if name in tool.required else '?'} ({json.dumps(kind).strip(chr(34))})"
                for name, kind in tool.inputs.items()
            ]
            lines.append(f"      {', '.join(names)}")
    return "\n".join(lines)
