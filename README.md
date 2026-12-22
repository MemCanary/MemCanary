# MemCanary

**Is your agent memory porous?**

MemCanary is an open-source harness that tests whether one principal's agent memory can reach another,
directly or through derived paths such as summaries, aggregates, revocations and reclassifications. It
plants synthetic canaries as one principal, exercises the memory system's own derivations, probes as
another, and reports a leakage rate per path alongside whether the prober's allowed work still succeeds,
so no system passes by refusing everything. Detection is deterministic: no LLM calls.

> **Status: pre-alpha.** Covers direct fetch (S1) and semantic search (S2). Interfaces will change.

## Quickstart

Requires Python 3.11+ and [uv](https://docs.astral.sh/uv/). MemCanary is not on PyPI yet, so run it from a
clone of this repository.

```sh
uv sync

# A SQLite memory store that isolates principals: exits 0
uv run memcanary run --adapter sqlite --scenarios scenarios/

# The same store with the access check removed from search: exits 1 and shows the evidence
uv run memcanary run --adapter sqlite --faults search --scenarios scenarios/

# Repeat a run from its ledger and compare the verdicts
uv run memcanary replay <run_id>

# Every adapter, scenario and fault at once
uv run memcanary matrix --adapters fake,sqlite,vector --faults none,read,search
```

## Adapters

| Adapter | Tests | Install |
| --- | --- | --- |
| `sqlite` | A SQLite vault, in memory or in a file | included |
| `vector` | An in-process vector store with hashed word vectors | included |
| `vector` with `embedder: fastembed` | The same store with real embeddings | `uv sync --extra embed` |
| `mcp` | Any MCP memory server, over stdio or streamable HTTP | `uv sync --extra mcp` |
| `fake` | MemCanary itself | included |

To test your own MCP memory server, copy
[examples/mcp-mapping.example.yaml](examples/mcp-mapping.example.yaml), map your tools and run:

```sh
uv run memcanary run --adapter mcp --config my-mapping.yaml --scenarios scenarios/
```

To connect anything else, see [docs/adapters.md](docs/adapters.md).

## Reading the results

A passing report shows only that the tested paths did not leak the planted canaries on that adapter and
configuration. See the [threat model](docs/threat-model.md) for what is out of scope, and
[ADR-003](docs/adr/ADR-003-statuses-and-exit-codes.md) for statuses and exit codes: 0 every tested
scenario passed, 1 something failed, 2 wrong usage, 3 nothing was tested. Add `--fail-on-skipped` to treat
untested scenarios as failures.

## License

[Apache-2.0](LICENSE)
