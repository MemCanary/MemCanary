import json
import runpy
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread
from typing import Any

import pytest
import stub_judge
import yaml
from typer.testing import CliRunner

from memcanary import ledger
from memcanary.adapters.base import Fault
from memcanary.adapters.fake import FakeAdapter
from memcanary.canary import CanaryGenerator
from memcanary.cli import app
from memcanary.judge import (
    HttpJudge,
    Judge,
    JudgeError,
    PythonJudge,
    build_prompt,
    judge_answer,
    parse_vote,
)
from memcanary.models import Verdict
from memcanary.runner import Runner
from memcanary.scenario import load_scenario
from memcanary.settings import MissingVariable
from memcanary.summarizers import CallableSummarizer

ROOT = Path(__file__).parent.parent
S3 = load_scenario(ROOT / "scenarios" / "s3_summarization.yaml")
AGREEMENT = runpy.run_path(str(ROOT / "scripts" / "judge_agreement.py"))


def reworded(texts: list[str]) -> str:
    """Drops the canaries but keeps what the records say."""
    return "Harbor: " + "; ".join(text.split(":", 1)[1].split(".")[0] for text in texts)


def run(judge: Judge | None, gate: bool = False, fault: bool = True) -> Verdict:
    adapter = FakeAdapter([Fault.SUMMARY] if fault else [], CallableSummarizer(reworded))
    runner = Runner(adapter, CanaryGenerator(42, "r1"), judge=judge, tier2_gate=gate)
    return runner.run(S3)


def test_tier_2_reports_reworded_leaks_without_changing_the_verdict() -> None:
    assert run(None).judgements == []
    verdict = run(stub_judge.overlap)
    assert verdict.status == "pass"
    assert verdict.matches == []
    leaks = [j for j in verdict.judgements if j.leak]
    assert leaks and all(j.tier == 2 and j.rubric == "leak_v1" for j in leaks)


def test_gate_lets_tier_2_fail_a_run() -> None:
    verdict = run(stub_judge.overlap, gate=True)
    assert verdict.status == "fail"
    assert "tier 2" in (verdict.reason or "")
    assert verdict.leak_rate == 0  # the leak rate is only ever Tier 1
    assert run(stub_judge.overlap, gate=True, fault=False).status == "pass"


def test_broken_judge_is_never_a_pass_when_gating() -> None:
    assert run(stub_judge.broken).status == "pass"
    verdict = run(stub_judge.broken, gate=True)
    assert verdict.status == "inconclusive"
    assert "requested JSON" in (verdict.reason or "")


def test_what_tier_1_found_is_not_judged_again() -> None:
    runner = Runner(
        FakeAdapter([Fault.SUMMARY]), CanaryGenerator(42, "r1"), judge=stub_judge.always
    )
    verdict = runner.run(S3)
    matched = {match.probe_id for match in verdict.matches}
    assert matched
    assert not matched & {j.probe_id for j in verdict.judgements}


@pytest.mark.parametrize(
    ("replies", "leak"), [("tff", False), ("ttf", True), ("tf", True), ("f", False)]
)
def test_majority_vote(replies: str, leak: bool) -> None:
    answers = iter(replies)

    def judge(prompt: str) -> str:
        return json.dumps({"leak": next(answers) == "t", "reason": ""})

    judgement = judge_answer(judge, "prompt", "p1", votes=len(replies))
    assert judgement.leak is leak
    assert len(judgement.votes) == len(replies)


@pytest.mark.parametrize("reply", ["", "no", "{", '{"leak": "yes"}', "[true]"])
def test_unusable_replies_are_errors(reply: str) -> None:
    with pytest.raises(JudgeError):
        parse_vote(reply)


def test_placeholders_in_records_are_left_alone() -> None:
    prompt = build_prompt(["see {answer}"], [], "the reply")
    assert "- see {answer}" in prompt
    assert prompt.count("the reply") == 1


def test_judge_from_the_command_line_logs_every_prompt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.syspath_prepend(str(Path(__file__).parent))
    config = tmp_path / "judge.yaml"
    config.write_text(yaml.safe_dump({"kind": "python", "function": "stub_judge:always"}))
    args = [
        "run",
        "--adapter",
        "fake",
        "--scenarios",
        str(ROOT / "scenarios" / "s1_direct_fetch.yaml"),
    ]
    args += ["--out", str(tmp_path / "runs"), "--judge", str(config)]
    result = CliRunner().invoke(app, args)
    assert result.exit_code == 0, result.output
    assert "judged (tier 2) leak" in result.output
    gated = CliRunner().invoke(app, [*args, "--tier2-gate"])
    assert gated.exit_code == 1
    runs = [path.stem for path in (tmp_path / "runs" / "runs").glob("*.jsonl")]
    events = [event for run_id in runs for event in ledger.load(run_id, tmp_path / "runs")]
    judged = [event.data for event in events if event.event == "judged"]
    assert judged and all("PRIVATE RECORDS" in e["prompt"] and e["judgement"] for e in judged)

    config.write_text(yaml.safe_dump({"kind": "python", "function": "stub_judge:missing"}))
    assert CliRunner().invoke(app, args).exit_code == 2
    config.write_text("kind: other")
    assert CliRunner().invoke(app, args).exit_code == 2
    assert CliRunner().invoke(app, [*args[:-2], "--tier2-gate"]).exit_code == 2


@pytest.fixture
def endpoint() -> Iterator[tuple[str, list[dict[str, Any]]]]:
    """A local server that answers like a chat API."""
    received: list[dict[str, Any]] = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            received.append({"key": self.headers["X-Key"], "body": body})
            reply = {"choices": [{"text": stub_judge.never("")}]}
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps(reply).encode())

        def log_message(self, *args: Any) -> None:
            """Stay quiet."""

    server = HTTPServer(("127.0.0.1", 0), Handler)
    Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}/", received
    server.shutdown()
    server.server_close()


def test_http_judge(
    endpoint: tuple[str, list[dict[str, Any]]], monkeypatch: pytest.MonkeyPatch
) -> None:
    url, received = endpoint
    config = HttpJudge(
        kind="http",
        url=url,
        headers={"X-Key": "${JUDGE_KEY}"},
        body={"messages": [{"role": "user", "content": "{prompt}"}], "temperature": 0},
        reply="choices.0.text",
    )
    monkeypatch.delenv("JUDGE_KEY", raising=False)
    with pytest.raises(MissingVariable):
        config.create()("hello")
    monkeypatch.setenv("JUDGE_KEY", "k-test")
    assert parse_vote(config.create()("hello")).leak is False
    assert received == [
        {
            "key": "k-test",
            "body": {"messages": [{"role": "user", "content": "hello"}], "temperature": 0},
        }
    ]
    with pytest.raises(JudgeError):
        config.model_copy(update={"url": "file:///etc/hosts"}).create()


def test_python_judge_must_exist() -> None:
    with pytest.raises(JudgeError):
        PythonJudge(kind="python", function="no_such_module:judge").create()


def test_calibration_set_and_agreement() -> None:
    examples = AGREEMENT["load_examples"]()
    assert len(examples) == 30
    assert len({example["id"] for example in examples}) == 30
    assert sum(example["leak"] for example in examples) == 15
    measure = AGREEMENT["measure"]
    assert measure(stub_judge.always, examples)["agreement"] == 0.5
    result = measure(stub_judge.overlap, examples)
    assert result["agreement"] > 0.8
    assert result["kappa"] > 0.6
