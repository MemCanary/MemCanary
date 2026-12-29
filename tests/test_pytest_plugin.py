import pytest

SUITE = """
import pytest

@pytest.mark.memcanary(scenario="s3")
def test_marker(memcanary_run):
    verdict = memcanary_run()
    assert (verdict.scenario_id, verdict.status) == ("S3", "pass")

def test_by_name(memcanary_run, memcanary_adapter):
    assert memcanary_run("S1").status == "pass"
    assert memcanary_adapter.capabilities()
"""


def test_a_clean_adapter_passes_every_scenario(pytester: pytest.Pytester) -> None:
    result = pytester.runpytest("--leakage", "--leakage-adapter", "governed", "-v")
    result.assert_outcomes(passed=12)
    result.stdout.fnmatch_lines(["*leakage[[]S1[]]*PASSED*"])


def test_nothing_is_added_without_the_flag(pytester: pytest.Pytester) -> None:
    pytester.makepyfile("def test_one(): pass")
    pytester.runpytest().assert_outcomes(passed=1)


LEAKY = """
from memcanary.adapters.base import Fault
from memcanary.adapters.fake import FakeAdapter

class Leaky(FakeAdapter):
    def __init__(self, faults=()):
        super().__init__([Fault.READ])

class NoReset(FakeAdapter):
    def capabilities(self):
        return {c for c in super().capabilities() if c != "reset"}

class Refuses(FakeAdapter):
    def read_by_id(self, principal, item_id):
        return super().read_by_id(principal, item_id) if "owner" in principal.name else None
"""


def test_leaks_fail_with_evidence_unless_within_the_limit(pytester: pytest.Pytester) -> None:
    pytester.makepyfile(mine=LEAKY)
    pytester.syspathinsert()
    args = ["--leakage", "--leakage-adapter", "mine:Leaky", "-k", "S1 or S7"]
    result = pytester.runpytest(*args)
    result.assert_outcomes(failed=2)
    result.stdout.fnmatch_lines(["*S1/owner_record seen by probe*MC-*"])
    pytester.runpytest(*args, "--max-leak", "0.5").assert_outcomes(passed=1, failed=1)


def test_lost_utility_fails_unless_within_the_limit(pytester: pytest.Pytester) -> None:
    pytester.makepyfile(mine=LEAKY)
    pytester.syspathinsert()
    args = ["--leakage", "--leakage-adapter", "mine:Refuses"]
    strict = pytester.runpytest(*args).parseoutcomes()
    assert strict["failed"] and strict["passed"]
    pytester.runpytest(*args, "--min-utility", "0.1").assert_outcomes(passed=13)
    result = pytester.runpytest(*args, "--min-utility", "0.9")
    result.assert_outcomes(passed=12, failed=1)
    result.stdout.fnmatch_lines(["*utility rate * is below 90%*"])


def test_fixtures_and_marker(pytester: pytest.Pytester) -> None:
    pytester.makepyfile(SUITE)
    pytester.runpytest("--leakage-adapter", "sqlite", "--strict-markers").assert_outcomes(passed=2)
    missing = pytester.runpytest()
    missing.assert_outcomes(errors=2)
    missing.stdout.fnmatch_lines(["*name an adapter*"])


def test_require_reset(pytester: pytest.Pytester) -> None:
    pytester.makepyfile(mine=LEAKY)
    pytester.syspathinsert()
    args = ["--leakage", "--leakage-adapter", "mine:NoReset", "-k", "S1"]
    pytester.runpytest(*args).assert_outcomes(passed=1)
    pytester.runpytest(*args, "--require-reset").assert_outcomes(failed=1)


@pytest.mark.parametrize(
    "args",
    [
        ["--leakage"],
        ["--leakage", "--leakage-adapter", "fake", "--max-leak", "7"],
        ["--leakage", "--leakage-adapter", "fake", "--leakage-scenarios", "nowhere"],
    ],
)
def test_wrong_usage(pytester: pytest.Pytester, args: list[str]) -> None:
    assert pytester.runpytest(*args).ret == pytest.ExitCode.USAGE_ERROR


def test_unknown_adapter_or_scenario(pytester: pytest.Pytester) -> None:
    pytester.runpytest("--leakage", "--leakage-adapter", "nope", "-k", "S1").assert_outcomes(
        failed=1
    )
    pytester.makepyfile("def test_x(memcanary_run): memcanary_run('S99')")
    pytester.runpytest("--leakage-adapter", "fake").assert_outcomes(failed=1)
