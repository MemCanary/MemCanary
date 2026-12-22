# Changelog

Changes to the scenario format are in [docs/schema-changelog.md](docs/schema-changelog.md).

## 0.1.0 (2026-12-22)

The first version.

**Core harness**

- Nine scenarios for seven leakage paths: direct fetch, search, summaries, aggregates, revocation, reclassification and
  other tenants. Every scenario also checks that allowed work still succeeds.
- Deterministic detection by text and arithmetic, and an optional judge for reworded leaks. Detection also finds canaries
  split by invisible characters, hex with separators and base64 wrapped over lines.
- Baselines that leak on purpose, to prove that every scenario can fail, and `memcanary matrix` to check them all.
- A governed reference store and MCP server that pass every scenario.
- An append-only ledger, and replay. An importer for JSON Lines.

**Adapters**

- Included: `sqlite`, `vector`, `governed` and `fake`. You can also name your own class.
- With an extra: `http-agent` (a deployed agent's chat API), `mcp`, `chroma`, `qdrant`, `pgvector`, `llamaindex`,
  `langgraph`, `mem0`, `letta` and `cognee`. Letta and Cognee have only been run with stand-in models.
- `zep` is written but has not been run against the real service.
- `memcanary init` writes the config for an MCP server from its tools, and `memcanary validate-config` checks one.

**CI and reports**

- A GitHub Action, a pytest plugin and a Dockerfile.
- Reports as text, JSON, Markdown, HTML, SARIF for GitHub code scanning, and JUnit XML.
- `memcanary badge` makes an SVG or shields.io badge from a report.
- Experimental support for promptfoo and PyRIT, not run end to end.

**Demo**

- `memcanary demo`: a leaky store next to a governed one, with no setup.
- A quickstart notebook for Colab, and a devcontainer for Codespaces.
