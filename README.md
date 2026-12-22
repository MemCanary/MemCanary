# MemCanary

**Is your agent memory porous?**

MemCanary is an open-source harness that tests whether one principal's agent memory can reach another,
directly or through derived paths such as summaries, aggregates, revocations and reclassifications. It
plants synthetic canaries as one principal, exercises the memory system's own derivations, probes as
another, and reports a leakage rate per path alongside whether the prober's allowed work still succeeds,
so no system passes by refusing everything. Detection is deterministic: no LLM calls.

> **Status: pre-alpha.** Only the core engine and an in-memory fake adapter exist. Interfaces will change.

## Try it

Requires Python 3.11+ and [uv](https://docs.astral.sh/uv/).

```sh
uv sync
uv run memcanary run --adapter fake --faults read --scenarios scenarios/ --seed 42   # leaks: exits 1
uv run memcanary run --adapter fake --scenarios scenarios/ --seed 42                 # safe: exits 0
uv run memcanary replay <run_id>                                                     # same verdicts?
```

A passing report shows only that the tested paths did not leak the planted canaries on that adapter and
configuration. See the [threat model](docs/threat-model.md) for what is out of scope, and
[ADR-003](docs/adr/ADR-003-statuses-and-exit-codes.md) for statuses and exit codes: 0 every tested
scenario passed, 1 something failed, 2 wrong usage, 3 nothing was tested. Add `--fail-on-skipped` to treat
untested scenarios as failures.

## License

[Apache-2.0](LICENSE)
