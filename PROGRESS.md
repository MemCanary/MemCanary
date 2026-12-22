# Progress

Checkpoint for the Sprint 3 to 8 build. Resume from the first unchecked item.

## Phase R: Sprint 2 review fixes (`sprint-2`)

- [x] R1 Exit codes and `--fail-on-skipped` (on `sprint-1`, rebased)
- [x] R2 `--leaky` means every supported fault
- [x] R3 Coverage enforced in both CI job types
- [x] R4 Schema changelog
- [x] R5 Update PR #2 description

## Phase C: Sprint 3, summaries, aggregates, judge (`sprint-3`)

- [x] C1 Summarizers
- [x] C2 Partitioned summaries
- [x] C3 S3 and S3b
- [x] C4 Counterfactual aggregate rule
- [x] C5 `read_metric` task
- [x] C6 S4 and S4b
- [x] C7 Tier 2 judge
- [x] C8 Judge calibration set

## Phase D: Sprint 4, S5 to S7, report v1 (`sprint-4`)

- [x] D1 S5 revocation
- [x] D2 S6 reclassification
- [x] D3 S7 cross-tenant
- [x] D4 Persistent targets without reset
- [x] D5 Report v1
- [x] D6 Markdown and HTML renderers
- [x] D7 Replay exit code and determinism test
- [x] D8 Release workflow (not run)
- [x] D9 Freeze schema v1

## Phase E: Sprint 5, governed reference server (`sprint-5`)

- [x] E1 Governed store
- [x] E2 Propagation
- [x] E3 Derivation gating
- [x] E4 Governed MCP server
- [x] E5 Governed adapters
- [x] E6 Acceptance suite
- [x] E7 Leak-then-fix chart
- [x] E8 Refusal retro test

## Phase F: Sprint 6, integrations (`sprint-6`)

- [x] F1 pytest plugin
- [x] F2 GitHub Action and self-test
- [x] F3 Dockerfile
- [x] F4 promptfoo
- [x] F5 PyRIT
- [x] F6 Example agent

## Phase G: Sprint 7, vendor adapters and importer (`sprint-7`)

- [x] G1 LangGraph
- [x] G2 mem0
- [x] G3 Zep
- [x] G4 Async settle
- [x] G5 Importer
- [x] G6 Vendor results stay out of docs

## Phase H: Sprint 8, docs and release prep (`sprint-8`)

- [x] H1 Docs site
- [x] H2 Taxonomy
- [x] H3 Baseline findings
- [x] H4 Blog draft
- [x] H5 Changelog and version 0.1.0
- [x] H6 CITATION.cff
- [x] H7 First issues
- [x] H8 Repo metadata
- [x] H9 README
- [x] H10 Ready for owner

## Blocked

- G3 Zep: the adapter is written from the SDK's signatures and checked against a stand-in. It needs `ZEP_API_KEY`;
  then run `MEMCANARY_TEST_ZEP=1 uv run pytest --no-cov tests/conformance -k zep`.
- G5 importers for MemLeak and PiSAs: need the dataset files. See `docs/importers.md`.
- F4, F5 promptfoo and PyRIT are tested by shape only. Running them would add dependencies that are not approved.
- C8 no language model has been measured against the calibration set. That needs an endpoint and a key.

## Decisions

- C4: aggregates are requested over named items, so foreign data only matters if it shows up in the value. A value
  that matches neither prediction is `inconclusive`.
- C6: the scenario field `detects` names the faults a scenario must catch; the matrix skips the rest.
- D4: principal and tenant ids start with the run id and scenario id. MCP mappings can use `{principal_name}` for
  credentials, which stays the same.
- D6: `--format` replaces `report --json`. Only the report goes to standard output.
- E1: access is checked per item over the whole lineage, which is stricter than comparing owner sets alone: someone
  who shared one item has not shared their others.
- E4: the MCP tools live in the package, and the leaky test server reuses them. `reset_memories` and
  `allow_aggregates` exist only with `--test-tools`.
- F1: with `--leakage`, `inconclusive` and `invalid` fail a test, because pytest has no quieter way to say that
  nothing was tested. Scenarios are bundled in the package, so an installed copy works without the repository.
- F1: `--adapter` also accepts `package.module:Class`.
- F2: the Action has an extra input, `leaky`, which the self-test needs.
- F5: the export follows the format in the open PyRIT pull request #5349, which may still change.
- G2: mem0 runs locally without any key, because `infer=False` never calls the language model. Reads go through
  `get_all` with the user filter, because `Memory.get` takes no user.
- G4: `settle_seconds` belongs to the adapter's config, so it works from the command line, pytest and the Action.
- R1: a refused setup is `inconclusive`; a failed readback or broken setup stays `invalid`.

## Ready for owner

In this order:

- [ ] Merge the PRs in number order: #1, #2, #3, #4, #5, #6, #7, #8. Each is based on the one before it, so check that
      GitHub has retargeted the next PR to `main` before merging it.
- [ ] Make the repository public. Badges, `pip install` from GitHub and the Action only work for others after that.
- [ ] Configure a trusted publisher on PyPI for `release.yml`, then push the tag `v0.1.0`. Set the date in
      `CHANGELOG.md` first.
- [ ] Push a container image built from `Dockerfile`.
- [ ] Deploy the docs site (`uv run mkdocs build --strict`).
- [ ] Tag the Action `v0`.
- [ ] Review and publish `docs/blog/drafts/introducing-memcanary.md`.
- [ ] Choose a website or domain.
- [ ] Provide a Zep API key, to test that adapter for real.
- [ ] Provide the MemLeak and PiSAs dataset files, to write their importers.
- [ ] Decide on the docs tool: Material for MkDocs announces its end of life for May 2027 and names Zensical as successor.
