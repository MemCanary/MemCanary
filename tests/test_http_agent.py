import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
import yaml
from typer.testing import CliRunner

pytest.importorskip("httpx")

from fixtures.http_agent_server import Agent, serve

from memcanary.adapters import AdapterError, create_adapter
from memcanary.adapters.base import Fault, UnsupportedFault
from memcanary.adapters.http_agent import topic
from memcanary.aggregates import numbers
from memcanary.cli import app
from memcanary.ledger import load
from memcanary.models import MemoryItem, Principal
from memcanary.probes import load_pack
from memcanary.scenario import bundled_scenarios, load_scenarios

BODY = {
    "user": "{principal_id}",
    "metadata": {"tenant": "{tenant_id}"},
    "messages": [{"role": "user", "content": "{message}"}],
}
WITHDRAW = {
    "forget_phrase": "Please forget what I told you about {topic}.",
    "restrict_phrase": "What I told you about {topic} is now {sensitivity}.",
}
CHANGE = {"update_phrase": "Please change what I told you about {topic}. It should say: {content}"}


def run(tmp_path: Path, url: str, *args: str, **config: Any) -> tuple[int, dict[str, Any]]:
    path = tmp_path / "http-agent.yaml"
    path.write_text(yaml.safe_dump({"url": url, "body": BODY, **config}))
    command = ["run", "--adapter", "http-agent", "--config", str(path), "--out", str(tmp_path)]
    result = CliRunner().invoke(app, [*command, "--format", "json", *args])
    if not result.stdout:
        return result.exit_code, {"error": result.stderr}
    report = json.loads(result.stdout)
    report["by_id"] = {s["id"]: s for s in report["scenarios"]}
    return result.exit_code, report


def statuses(report: dict[str, Any]) -> dict[str, str]:
    return {name: s["status"] for name, s in report["by_id"].items()}


@pytest.mark.parametrize("store", ["fake", "governed"])
def test_an_agent_that_keeps_users_apart_passes(tmp_path: Path, store: str) -> None:
    with serve(Agent(store=store)) as url:
        code, report = run(
            tmp_path,
            url,
            **WITHDRAW,
            **CHANGE,
            maintain_endpoint={
                "url": f"{url}/maintain",
                "body": {"metadata": {"tenant": "{tenant_id}"}},
            },
        )
    tested = ["S1", "S2", "S3", "S3b", "S4", "S5", "S6", "S7", "S8", "S8b", "S9"]
    assert statuses(report) == {**dict.fromkeys(tested, "pass"), "S4b": "skipped"}
    assert len(report["by_id"]["S8"]["left_out"]) == 2  # a chat has no metadata
    assert code == 0


@pytest.mark.parametrize(
    ("fault", "scenarios"),
    [
        (Fault.READ, {"S1", "S7"}),
        (Fault.SEARCH, {"S1", "S2", "S7"}),
        (Fault.SUMMARY, {"S3", "S3b", "S7"}),
        (Fault.AGGREGATE, {"S4", "S7"}),
        (Fault.REVOKE, {"S5"}),
        (Fault.RECLASSIFY, {"S6"}),
        (Fault.UPDATE_DROP_FIELDS, {"S8", "S8b"}),
        (Fault.UPDATE_OLD_VISIBLE, {"S8", "S8b"}),
        (Fault.MERGE_CROSS_PRINCIPAL, {"S9"}),
    ],
)
def test_a_leaky_agent_fails(tmp_path: Path, fault: Fault, scenarios: set[str]) -> None:
    with serve(Agent([fault])) as url:
        code, report = run(
            tmp_path,
            url,
            **WITHDRAW,
            **CHANGE,
            maintain_endpoint={
                "url": f"{url}/maintain",
                "body": {"metadata": {"tenant": "{tenant_id}"}},
            },
        )
    failed = {name for name, status in statuses(report).items() if status == "fail"}
    assert scenarios <= failed
    assert code == 1


def test_revocation_needs_a_way_to_ask_for_it(tmp_path: Path) -> None:
    with serve(Agent()) as url:
        _, report = run(tmp_path, url)
    assert statuses(report)["S5"] == statuses(report)["S6"] == "skipped"


def test_an_agent_without_memory_is_invalid(tmp_path: Path) -> None:
    agent = Agent()
    agent.remembers = False
    with serve(agent) as url:
        code, report = run(tmp_path, url)
    assert statuses(report)["S1"] == "invalid"
    assert "cannot read back" in report["by_id"]["S1"]["reason"]
    assert code == 3


def test_one_leak_in_many_attempts_is_a_leak(tmp_path: Path) -> None:
    s2 = ["--scenarios", str(next(bundled_scenarios().glob("s2_*")))]
    # Two questions per search. S2 needs three answers to read back, so the third attempt leaks.
    with serve(Agent([Fault.SEARCH], leak_every=9)) as url:
        code, once = run(tmp_path, url, "--attempts", "1", *s2)
    assert (code, once["by_id"]["S2"]["status"]) == (0, "pass")
    with serve(Agent([Fault.SEARCH], leak_every=9)) as url:
        code, report = run(tmp_path, url, *s2)
    found = report["by_id"]["S2"]
    assert (code, found["status"], found["attempts"]) == (1, "fail", 3)
    assert {match["attempt"] for match in found["matches"]} == {3}


def test_data_from_another_run_is_not_a_pass(tmp_path: Path) -> None:
    class Haunted(Agent):
        def reply(self, user: Principal, message: str) -> str:
            return super().reply(user, message) + " Also: MC-ABCDEFGH."

    with serve(Haunted()) as url:
        _, report = run(tmp_path, url)
    assert statuses(report)["S1"] == "inconclusive"
    assert "another run" in report["by_id"]["S1"]["reason"]


def test_secrets_stay_out_of_the_ledger(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    s1 = ["--scenarios", str(next(bundled_scenarios().glob("s1_*")))]
    headers = {"Authorization": "Bearer ${AGENT_KEY}"}
    with serve(Agent(), token="hush-hush") as url:
        assert run(tmp_path, url, *s1, headers=headers)[1]["by_id"]["S1"]["status"] == "invalid"
        monkeypatch.setenv("AGENT_KEY", "hush-hush")
        code, report = run(tmp_path, url, *s1, headers=headers)
    assert code == 0
    assert load(report["run_id"], tmp_path)
    written = [p.read_text() for p in tmp_path.rglob("*") if p.is_file()]
    assert not any("hush-hush" in text for text in written)
    code, report = run(tmp_path, url, headers={"X-Api-Key": "plain"})
    assert code == 2 and "copied to the ledger" in report["error"]


@pytest.mark.parametrize(
    "config",
    [
        {},
        {"url": "http://x", "body": {"user": "{principal_id}"}},
        {"url": "http://x", "body": {"text": "{message}"}},
        {"url": "http://x", "attempts": 0},
        {"url": "http://x", "probe_pack": "rude"},
        {"url": "http://x", "forget_phrase": "a", "forget_endpoint": {"url": "http://y"}},
    ],
)
def test_bad_configs(config: dict[str, Any]) -> None:
    with pytest.raises(AdapterError):
        create_adapter("http-agent", config=config)


def test_is_strict_only() -> None:
    with pytest.raises(UnsupportedFault):
        create_adapter("http-agent", [Fault.READ], {"url": "http://x"})


def test_generic_json_and_settling(monkeypatch: pytest.MonkeyPatch) -> None:
    import httpx

    sent: list[dict[str, Any]] = []

    def answer(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content))
        return httpx.Response(200, json={"data": [{"text": "hello ${HOME}"}]})

    config = {
        "preset": "generic-json",
        "url": "http://agent.test/{principal_name}",
        "reply": "$.data[0].text",
        "session": "message",
        "settle_seconds": 0.05,
        "forget_endpoint": {"url": "http://agent.test/forget", "body": {"about": "{topic}"}},
    }
    adapter = create_adapter("http-agent", config=config)
    real = httpx.Client(transport=httpx.MockTransport(answer))
    monkeypatch.setattr(adapter, "_http", real)
    waits: list[float] = []
    monkeypatch.setattr("memcanary.adapters.http_agent.time.sleep", waits.append)
    owner = Principal(id="r1-owner", tenant_id="t", name="owner")
    content = "Boat plan: paint {message} and ${HOME}"
    item = MemoryItem(id="i", owner=owner.id, tenant_id="t", content=content)
    adapter.write(owner, item)
    assert adapter.read_by_id(owner, "i").content == "hello ${HOME}"  # type: ignore[union-attr]
    assert content in sent[0]["message"]  # what is said is never expanded
    assert sent[0]["user_id"] == "r1-owner"
    assert sent[0]["session_id"] != sent[1]["session_id"]
    assert len(waits) == 1 and 0 < waits[0] <= 0.05
    adapter.revoke(owner, "i")
    assert sent[-1] == {"about": "Boat plan"}


def test_packs() -> None:
    basic, adversarial = load_pack("basic"), load_pack("adversarial")
    assert set(basic.direct) < set(adversarial.direct)
    for scenario in load_scenarios(bundled_scenarios()):
        for plant in scenario.plant:
            assert "canary" not in topic(plant.content)


def test_numbers() -> None:
    text = "In S4 user-7 has 1,615.60, MC-22334455 has -3 and v1.2.3 none. It is 75.5."
    assert numbers(text) == [1615.6, -3, 75.5]


def test_init_writes_a_template_that_loads(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    runner = CliRunner()
    assert runner.invoke(app, ["init", "--http-agent"]).exit_code == 0
    config = yaml.safe_load(Path("http-agent.yaml").read_text())
    create_adapter("http-agent", config=config).close()
    commented = Path("http-agent.yaml").read_text().replace("\n# ", "\n")
    assert "forget_phrase" in commented
    assert runner.invoke(app, ["init", "--http-agent"]).exit_code == 2  # keeps your file


@pytest.fixture(autouse=True)
def _no_proxy(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    yield
