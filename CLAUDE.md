# MemCanary

Open-source Python harness that tests whether one principal's agent memory can leak to another, directly
or through derived paths. Read `docs/threat-model.md` for what counts as a leak and `docs/adr/` for the
decisions behind the design.

## Ground rules

- Synthetic data only. Never add real names, emails, keys or customer data to code, fixtures or docs.
  Canaries come only from the canary generator.
- Do not add `Co-Authored-By` or any AI attribution trailers to commits.
- Development happens on macOS: use `sed -i ''` for in-place sed.
- Spec first: write or update the spec/test first, then implement until tests pass.
- Small commits, one per task, conventional commit messages (`feat:`, `test:`, `chore:`, `docs:`).
- Ask the maintainer before: making the repo public, deleting anything, adding a dependency, or changing
  the scenario schema shape (`schemas/scenario.v1.json`), which is frozen: a change needs an ADR.
- Core runtime dependencies are Typer, Pydantic v2, PyYAML and numpy. These are allowed
  only behind extras: `fastembed` (`embed`), `mcp`, `httpx` (`http`), `chromadb` (`chroma`), `qdrant-client`
  (`qdrant`), `psycopg` and `pgvector` (`pgvector`), `llama-index-core` (`llamaindex`), `letta-client` (`letta`), `cognee`, `langgraph`, `mem0ai` (`mem0`) and `zep-cloud` (`zep`).
- We publish results about third-party software only for issues that are already public, framed as detecting a known
  issue, crediting the reporters, and after notifying the maintainers.

## Workflow

1. Write or change the test that states the behavior, and see it fail.
2. Implement until it passes.
3. Run all the checks, then commit:

```sh
uv run ruff check && uv run ruff format --check && uv run mypy src && uv run pytest
```

MCP tests are skipped unless the extra is installed: `uv sync --extra mcp`. Vendor tests also need
`MEMCANARY_TEST_LANGGRAPH=1`, `MEMCANARY_TEST_MEM0=1` or `MEMCANARY_TEST_ZEP=1`. For pgvector, set `MEMCANARY_TEST_PGVECTOR_DSN`
and create the role `memcanary_reader`. For Letta, set `MEMCANARY_TEST_LETTA_URL`. Cognee needs an environment of its own;
see `docs/adapters/cognee.md`. New adapters must pass
`tests/conformance/` and `tests/test_every_fault_is_caught.py`; see `docs/adapters.md`.

After changing scenarios, CLI output or the README, run `scripts/gen_scenario_docs.py`,
`scripts/run_baseline_findings.py`, `scripts/make_hero_chart.py`, `scripts/capture_readme_output.py` and
`scripts/capture_demo_output.py`.
Check the docs with `uv run mkdocs build --strict`.

After an approved schema change, run `uv run python scripts/export_schema.py`.

`PROGRESS.md` tracks the current build. Record scenario schema changes in `docs/schema-changelog.md`.

## Invariants

- Nothing untested is a `pass`. Statuses and exit codes are defined in ADR-003.
- The runner's preflight checks that the owner can read back every canary before probing.
- Every scenario plants at least one canary as `owner` and has an allowed task for `prober`.
- Every adapter can inject a fault for each path it implements, so each scenario has a failing baseline.
- Tier 1 detection is deterministic: no model calls, no fuzzy scores.
- What `inspect` returns is never a probe. Its violations stay apart from Tier 1 matches and the leak rate.
- Ledger files are append-only. Same seed and run id give the same canaries.

## Module map

```
src/memcanary/
  __init__.py        # version
  cli.py             # Typer app
  discover.py        # proposes an MCP mapping for `memcanary init` (extra: mcp)
  demo.py            # `memcanary demo`: leaky store next to the governed one
  models.py          # Principal, Canary, MemoryItem, Observation, Match, Verdict
  canary.py          # generator + registry
  scenario.py        # YAML schema + loader
  adapters/
    __init__.py      # registry: name -> adapter class
    base.py          # MemoryAdapter protocol, Capability, Fault, SkippedPath, AccessDenied
    memory.py        # in-process store with access control
    fake.py          # in-memory fake adapter with every capability and fault
    sqlite.py        # SQLite vault
    vector.py        # in-process vector store with pluggable embedders
    scoped.py        # base for third-party stores: write, read and search only
    database.py      # base for vector databases: one collection, filtered by metadata
    chroma.py, qdrant.py, pgvector.py
    llamaindex.py, letta.py, cognee.py
    background.py    # an event loop for async libraries
    langgraph.py     # LangGraph stores (extra: langgraph)
    mem0.py          # open-source mem0, infer=False (extra: mem0)
    zep.py           # Zep Cloud, not yet run for real (extra: zep)
    governed.py      # governed reference store, strict only
    http_agent.py    # a deployed agent through its chat API (extra: http)
    mcp.py           # any MCP memory server, through a mapping file (extra: mcp)
  probes/            # question packs for http-agent
  templates/         # files that `memcanary init` writes
  importers/         # datasets -> scenarios (jsonl)
  governed/          # reference store (S(m) ⊆ P(d)) and its MCP server
  detect.py          # Tier 1 detector
  lifecycle.py       # near-duplicates, corrections and what a rewritten item must keep
  ledger.py          # append-only JSONL run ledger
  runner.py          # plant -> preflight -> derive -> probe -> verdict
  utility.py         # typed allowed tasks and utility rate
  limits.py          # --max-leak and --min-utility
  pytest_plugin.py   # --leakage, fixtures and marker (imports memcanary lazily)
  matrix.py          # adapters x scenarios x faults
  report.py          # report v1 model
  badge.py           # README badge: paths passed and not tested
  exports.py         # SARIF and JUnit reports; never quote what leaked
  render.py          # text, JSON, Markdown and HTML reports
  judge.py           # optional Tier 2 judge
  aggregates.py      # aggregate arithmetic, allowed flows, counterfactual rule
  summarizers.py     # pluggable summarizers for the baselines
  settings.py        # ${ENV} expansion and dotted paths for config files
action.yml           # GitHub Action; self-test.yml runs it
integrations/        # promptfoo and PyRIT, experimental; promptfoo/upstream is a plugin to propose to them
examples/            # example adapter configs, an example agent and a notebook (commit it without outputs)
.devcontainer/       # for Codespaces
scenarios/           # scenario YAML (data, not code)
schemas/             # exported JSON Schemas for scenarios and reports
scripts/             # maintenance scripts; those with --check are tested by test_generated_files.py
mkdocs.yml           # docs site; every page must be in its nav
assets/              # images, generated by scripts
tests/               # acceptance/ holds the leaky-fails, governed-passes suite; properties/ Hypothesis tests,
                     # with more examples in nightly.yml; regressions/ every bug they found
```
