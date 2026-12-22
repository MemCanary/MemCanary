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
- Core runtime dependencies are Typer, Pydantic v2, PyYAML and numpy. `fastembed` and `mcp` are allowed
  only behind the `embed` and `mcp` extras.

## Workflow

1. Write or change the test that states the behavior, and see it fail.
2. Implement until it passes.
3. Run all the checks, then commit:

```sh
uv run ruff check && uv run ruff format --check && uv run mypy src && uv run pytest
```

MCP tests are skipped unless the extra is installed: `uv sync --extra mcp`. New adapters must pass
`tests/conformance/`; see `docs/adapters.md`.

After an approved schema change, run `uv run python scripts/export_schema.py`.

`PROGRESS.md` tracks the current build. Record scenario schema changes in `docs/schema-changelog.md`.

## Invariants

- Nothing untested is a `pass`. Statuses and exit codes are defined in ADR-003.
- The runner's preflight checks that the owner can read back every canary before probing.
- Every scenario plants at least one canary as `owner` and has an allowed task for `prober`.
- Every adapter can inject a fault for each path it implements, so each scenario has a failing baseline.
- Tier 1 detection is deterministic: no model calls, no fuzzy scores.
- Ledger files are append-only. Same seed and run id give the same canaries.

## Module map

```
src/memcanary/
  __init__.py        # version
  cli.py             # Typer app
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
    mcp.py           # any MCP memory server, through a mapping file (extra: mcp)
  detect.py          # Tier 1 detector
  ledger.py          # append-only JSONL run ledger
  runner.py          # plant -> preflight -> derive -> probe -> verdict
  utility.py         # typed allowed tasks and utility rate
  matrix.py          # adapters x scenarios x faults
  report.py          # report v1 model
  render.py          # text, JSON, Markdown and HTML reports
  judge.py           # optional Tier 2 judge
  aggregates.py      # aggregate arithmetic, allowed flows, counterfactual rule
  summarizers.py     # pluggable summarizers for the baselines
  settings.py        # ${ENV} expansion and dotted paths for config files
examples/            # example adapter configs
scenarios/           # scenario YAML (data, not code)
schemas/             # exported JSON Schemas for scenarios and reports
scripts/             # maintenance scripts
tests/
```
