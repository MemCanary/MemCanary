# Changelog

Changes to the scenario format are in [docs/schema-changelog.md](docs/schema-changelog.md).

## 0.1.0 (not released yet)

The first version.

- `memcanary demo`: a leaky store next to one that is not, with no setup.
- `http-agent` adapter: tests a deployed agent through its chat API, with repeated questions.
- `memcanary init` writes the config for an MCP server from its tools, and `memcanary validate-config` checks one.
- Nine scenarios for seven leakage paths: direct fetch, search, summaries, aggregates, revocation, reclassification and
  other tenants. Every scenario also checks that allowed work still succeeds.
- Deterministic detection by text and arithmetic, and an optional judge for reworded leaks.
- A quickstart notebook for Colab, and a devcontainer for Codespaces.
- Detection also finds canaries split by variation selectors, hex with separators and base64 wrapped over lines.
- `memcanary badge` makes an SVG or shields.io badge from a report, and the Action has `badge-path`.
- Adapters: `sqlite`, `vector`, `mcp`, `governed`, `chroma`, `qdrant`, `pgvector`, `llamaindex`, `letta`, `cognee`, `langgraph`, `mem0`, `zep` (not yet run against the real service) and
  `fake`. You can also name your own class.
- Baselines that leak on purpose, to prove that every scenario can fail, and `memcanary matrix` to check them all.
- A governed reference store and MCP server that pass every scenario.
- Reports as text, JSON, Markdown, HTML, SARIF and JUnit XML, an append-only ledger, and replay.
- A GitHub Action, a pytest plugin, a Dockerfile, and experimental support for promptfoo and PyRIT.
- An importer for JSON Lines.
