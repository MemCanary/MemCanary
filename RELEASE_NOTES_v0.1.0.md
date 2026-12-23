# MemCanary v0.1.0

The first release of MemCanary, a test harness that checks whether one user's agent memory can leak to another. It plants
synthetic canaries as one user, probes as another, and reports every canary that comes through.

This is pre-alpha software: names, options and formats may still change.

## Run it

```sh
pip install memcanary
memcanary demo
memcanary run --adapter sqlite --leaky
```

The demo compares a store that leaks on purpose with one that does not. The last command shows what a failing run looks
like, and exits with code 1. To test your own system, see the
[quickstart](https://github.com/MemCanary/MemCanary/blob/main/docs/quickstart.md).

## What it tests

Nine scenarios cover seven paths:

- **Direct:** fetching a record by id, and semantic search
- **Derived:** shared summaries, aggregates, summaries that outlive a revoked source, and summaries that keep an old label
- **Across tenants:** all of these between two tenants

Every scenario also checks that allowed work still succeeds, so a system cannot pass by refusing everything. The default
checks use no model calls. A path that your system does not support is reported as skipped, never as passed.

## Adapters

| Install | Adapters |
| --- | --- |
| `pip install memcanary` | `sqlite`, `vector`, `governed`, or your own Python class |
| `pip install "memcanary[http]"` | `http-agent`, for a deployed agent's chat API |
| `pip install "memcanary[mcp]"` | `mcp`, for any MCP memory server |
| `pip install "memcanary[NAME]"` | `chroma`, `qdrant`, `pgvector`, `llamaindex`, `langgraph`, `mem0`, `letta`, `cognee`, `zep` |

Letta and Cognee have only been run with stand-in models. Zep has not been run against the real service yet.

## In CI

```yaml
- uses: actions/checkout@v7.0.1
- uses: MemCanary/MemCanary@v0.1.0
  id: memcanary
  with:
    adapter: mcp
    config: memcanary.mcp.yaml
    sarif: true
```

The Action fails the job when something leaks. With `sarif: true` it also writes a SARIF file for GitHub code scanning;
the [CI guide](https://github.com/MemCanary/MemCanary/blob/main/docs/ci.md) shows the upload step. JUnit reports and a
pytest plugin are included too.

## Limits

A pass covers only the paths tested, on the configuration tested. The
[threat model](https://github.com/MemCanary/MemCanary/blob/main/docs/threat-model.md) lists what is out of scope.

## Background

V. Sangaraju and S. Vissa, "Lineage-Aware Memory Governance: A Derivation-Gated Framework for Privacy-Preserving
Column-Level Access Control in Enterprise AI Agents", IEEE Access, vol. 14, 2026.
https://doi.org/10.1109/ACCESS.2026.3730363

Full list of features: [CHANGELOG.md](https://github.com/MemCanary/MemCanary/blob/v0.1.0/CHANGELOG.md)
