"""Runs scenarios inside a pytest suite.

``pytest --leakage --leakage-adapter sqlite`` adds one test per scenario. The fixtures and
the marker also work without ``--leakage``.

MemCanary is imported only when needed, because pytest loads this module on every start.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

if TYPE_CHECKING:
    from memcanary.adapters.base import MemoryAdapter
    from memcanary.limits import Limits
    from memcanary.models import Verdict
    from memcanary.scenario import Scenario

SEED = 42


def pytest_addoption(parser: pytest.Parser) -> None:
    group = parser.getgroup("memcanary", "cross-principal memory leakage")
    group.addoption("--leakage", action="store_true", help="add one test per leakage scenario")
    group.addoption("--leakage-adapter", metavar="NAME", help="adapter, or package.module:Class")
    group.addoption("--leakage-config", type=Path, metavar="FILE", help="YAML adapter settings")
    group.addoption(
        "--leakage-scenarios", type=Path, metavar="PATH", help="your own scenarios (file or folder)"
    )
    group.addoption(
        "--max-leak", type=float, default=0.0, help="highest leak rate allowed per scenario (0)"
    )
    group.addoption(
        "--min-utility",
        type=float,
        help="lowest share of allowed tasks that must work (default: every one)",
    )
    group.addoption(
        "--require-reset", action="store_true", help="fail if the system cannot be emptied"
    )


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line(
        "markers", "memcanary(scenario): the scenario that the memcanary_run fixture runs"
    )
    if config.getoption("--leakage"):
        _limits(config)  # reports bad values before any test runs
        if not config.getoption("--leakage-adapter"):
            raise pytest.UsageError("--leakage needs --leakage-adapter")


def _limits(config: pytest.Config) -> Limits:
    from pydantic import ValidationError

    from memcanary.limits import Limits

    try:
        return Limits(
            max_leak=config.getoption("--max-leak"), min_utility=config.getoption("--min-utility")
        )
    except ValidationError as error:
        raise pytest.UsageError("--max-leak and --min-utility must be from 0 to 1") from error


class _Session:
    """One adapter and the verdicts so far, shared by all tests of a run."""

    def __init__(self, config: pytest.Config) -> None:
        self._config = config
        self._adapter: MemoryAdapter | None = None
        self.verdicts: list[Verdict] = []

    def scenarios(self) -> list[Scenario]:
        from memcanary.scenario import ScenarioError, bundled_scenarios, load_scenarios

        try:
            return load_scenarios(
                self._config.getoption("--leakage-scenarios") or bundled_scenarios()
            )
        except ScenarioError as error:
            raise pytest.UsageError(str(error)) from error

    def adapter(self) -> MemoryAdapter:
        from memcanary.adapters import AdapterError, create_adapter, read_config
        from memcanary.adapters.base import Capability

        if self._adapter is None:
            name = self._config.getoption("--leakage-adapter")
            if not name:
                pytest.fail("name an adapter with --leakage-adapter", pytrace=False)
            try:
                adapter = create_adapter(
                    name, config=read_config(self._config.getoption("--leakage-config"))
                )
            except AdapterError as error:
                pytest.fail(str(error), pytrace=False)
            if (
                self._config.getoption("--require-reset")
                and Capability.RESET not in adapter.capabilities()
            ):
                adapter.close()
                pytest.fail(f"--require-reset: adapter {name!r} cannot reset", pytrace=False)
            self._adapter = adapter
        return self._adapter

    def close(self) -> None:
        if self._adapter is not None:
            self._adapter.close()


def _run(adapter: MemoryAdapter, scenario: Scenario) -> Verdict:
    from memcanary.canary import CanaryGenerator
    from memcanary.ledger import new_run_id
    from memcanary.runner import Runner

    return Runner(adapter, CanaryGenerator(SEED, new_run_id())).run(scenario)


_SESSION = pytest.StashKey[_Session]()


def _session(config: pytest.Config) -> _Session:
    if _SESSION not in config.stash:
        config.stash[_SESSION] = _Session(config)
    return config.stash[_SESSION]


def pytest_unconfigure(config: pytest.Config) -> None:
    if _SESSION in config.stash:
        config.stash[_SESSION].close()


@pytest.hookimpl(tryfirst=True)  # so that -k and -m also select from the added tests
def pytest_collection_modifyitems(
    session: pytest.Session, config: pytest.Config, items: list[pytest.Item]
) -> None:
    if not config.getoption("--leakage"):
        return
    for scenario in _session(config).scenarios():
        items.append(
            ScenarioItem.from_parent(session, name=f"leakage[{scenario.id}]", scenario=scenario)
        )
    if config.getoption("--min-utility") is not None:
        items.append(UtilityItem.from_parent(session, name="leakage[utility]"))


class LimitExceeded(Exception):
    """A result to report without a traceback."""


class _Item(pytest.Item):
    def repr_failure(self, excinfo: pytest.ExceptionInfo[BaseException], style: Any = None) -> Any:
        if isinstance(excinfo.value, LimitExceeded):
            return str(excinfo.value)
        return super().repr_failure(excinfo, style)

    def reportinfo(self) -> tuple[Path, int | None, str]:
        return self.config.rootpath, None, self.name


class ScenarioItem(_Item):
    def __init__(self, *, scenario: Scenario, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.scenario = scenario

    def runtest(self) -> None:
        shared = _session(self.config)
        verdict = _run(shared.adapter(), self.scenario)
        shared.verdicts.append(verdict)
        if verdict.status == "skipped":
            pytest.skip(verdict.reason or "")
        # Unlike the command line, a test that could not reach a result does not go unnoticed.
        untested = verdict.status in ("inconclusive", "invalid")
        if untested or not _limits(self.config).allows(verdict):
            raise LimitExceeded(_explain(self.scenario, verdict))


class UtilityItem(_Item):
    def runtest(self) -> None:
        from memcanary.utility import utility_rate

        rate = utility_rate(_session(self.config).verdicts)
        wanted = _limits(self.config).min_utility
        if rate is None:
            pytest.skip("no allowed task was tried")
        if wanted is not None and rate < wanted:
            raise LimitExceeded(f"utility rate {rate:.0%} is below {wanted:.0%}")


def _explain(scenario: Scenario, verdict: Verdict) -> str:
    lines = [f"{scenario.id} {scenario.title}: {verdict.status}", f"  {verdict.reason}"]
    lines += [f"  {m.canary_id} seen by probe {m.probe_id}: {m.excerpt!r}" for m in verdict.matches]
    lines += [f"  stored access of {v.item}: {v.detail}" for v in verdict.violations]
    return "\n".join(lines)


@pytest.fixture(scope="session")
def memcanary_adapter(request: pytest.FixtureRequest) -> Iterator[MemoryAdapter]:
    """The adapter chosen on the command line. Override it to test an object of your own."""
    yield _session(request.config).adapter()


@pytest.fixture
def memcanary_run(
    request: pytest.FixtureRequest, memcanary_adapter: MemoryAdapter
) -> Callable[..., Verdict]:
    """A function that runs a scenario, given by id or by the marker, and returns its verdict."""
    marker = request.node.get_closest_marker("memcanary")
    default = marker.kwargs.get("scenario") if marker else None

    def run(scenario: str | None = None) -> Verdict:
        wanted = scenario or default
        if wanted is None:
            raise pytest.UsageError("name a scenario, or use @pytest.mark.memcanary(scenario=...)")
        known = {s.id.casefold(): s for s in _session(request.config).scenarios()}
        if wanted.casefold() not in known:
            raise pytest.UsageError(f"no scenario {wanted!r}; available: {sorted(known)}")
        return _run(memcanary_adapter, known[wanted.casefold()])

    return run
