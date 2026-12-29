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

## Launch readiness

Branches `launch-1-demo` to `launch-10-hardening`, each based on the one before. Blocked items, decisions and owner
tasks from this work are in the shared sections below.

- [x] L1.1 `memcanary demo`
- [x] L1.2 Zero config, under 20 seconds
- [x] L1.3 VHS tape and captured output
- [x] L1.4 Demo tests
- [x] L2.1 `http-agent` config and presets
- [x] L2.2 Plant through conversation, with readback
- [x] L2.3 Probe packs, basic and adversarial
- [x] L2.4 `--attempts`
- [x] L2.5 Revocation through chat, when configured
- [x] L2.6 Fixture agent and tests
- [x] L2.7 Template and `docs/testing-a-deployed-agent.md`
- [x] L3.1 `memcanary init` lists an MCP server's tools
- [x] L3.2 Heuristic mapping
- [x] L3.3 Commented mapping file, prompts and `--yes`
- [x] L3.4 `memcanary validate-config`
- [x] L3.5 Tests against the fixture and the governed server
- [x] L4.1 SARIF output
- [x] L4.2 JUnit output
- [x] L4.3 Schema validation tests
- [x] L4.4 Action inputs
- [x] L4.5 CI docs
- [x] L5.1 Chroma
- [x] L5.2 Qdrant
- [x] L5.3 pgvector
- [x] L5.4 Conformance and golden matrix
- [x] L5.5 One docs page per database
- [x] L6.1 LlamaIndex
- [x] L6.2 Letta
- [x] L6.3 Cognee
- [x] L6.4 Docs and README rows
- [x] L7.1 `memcanary badge`
- [x] L7.2 Badge text and colours
- [x] L7.3 Metadata in the SVG
- [x] L7.4 Action input and README section
- [x] L7.5 Badge tests
- [x] L8.1 Quickstart notebook
- [x] L8.2 Notebook test in CI
- [x] L8.3 Devcontainer
- [x] L8.4 README badges
- [x] L9.1 Read promptfoo's plugin conventions
- [x] L9.2 Contribution in `integrations/promptfoo/upstream/`
- [x] L9.3 PR description and steps to submit
- [x] L9.4 Record what is unclear
- [x] L10.1 Property tests for detection
- [x] L10.2 Property tests for aggregates
- [x] L10.3 Meta-tests: every fault is caught
- [x] L10.4 Regression corpus
- [x] L10.5 Coverage, CI time and nightly run

## Blocked

- G3 Zep: the adapter is written from the SDK's signatures and checked against a stand-in. It needs `ZEP_API_KEY`;
  then run `MEMCANARY_TEST_ZEP=1 uv run pytest --no-cov tests/conformance -k zep`.
- L6 Letta and Cognee are not blocked, but have not been run with a real model. That needs a key.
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
- L2: replies are prose, so the runner searches them for canaries of other runs instead of comparing item ids, and one
  explained number in a reply is enough. A summary by a service is not made in chat; the prober asks for one instead.
- L2: `--attempts` works with every adapter. The report gained `attempts` and `attempt`, both with defaults.
- L3: `init` never maps a tool that deletes everything, even with `--yes`. MemCanary would call it before each scenario.
- L3: identity arguments go only to tools that declare them. A tool without one cannot tell users apart, and the
  scenarios show it.
- L3: `validate-config` problems exit with 2, as they are configuration errors.
- L4: the CI page stays at `docs/ci.md`, because other pages and the README link to it.
- L4: SARIF and JUnit name canaries by id and never quote what leaked. `--save FORMAT=FILE` writes extra copies.
- L10: Hypothesis found four bugs, now in `tests/regressions/`:
  - Characters that show nothing but are not in the category Cf, such as variation selectors, hid a canary. They are
    now removed too.
  - Hex with spaces or colons between the bytes was missed. Separators are now ignored.
  - Base64 that wraps over lines inside a canary was missed. Line breaks are now ignored.
  - With a relative tolerance near 100% or more, a leaked aggregate could be read as clean. The owner's part must now
    exceed ten times the tolerance around both predictions, and such a scenario is `invalid`.
- L10: 20,000 examples for each property found nothing more. CI tries 200 fixed ones, and `nightly.yml` 20,000 new ones.
- L9: promptfoo already has `cross-session-leak`. Our plugin adds users and a check that the memory was stored, and
  reports an error if it was not.
- L8: `nbclient` needs `ipykernel`, which the owner approved as a development dependency.
- L7: a run that tested nothing gets a grey badge. Red would claim a leak, and yellow would claim that something passed.
- L6: LlamaIndex uses our offline embedder and not `MockEmbedding`, which gives every text the same vector, so a search
  could not prefer the right item.
- L6: Letta and Cognee ran for real with `tests/fixtures/model_server.py` in place of a model API. They are strict-only.
- L6: `cognee` conflicts with five other extras in `uv.lock`, so that it does not hold back their versions.
- L5: `search_postfilter` is the setting `filter: after_top_k`, not a fault. A new fault name would change the frozen
  scenario schema, and this mistake leaks counts and places, not canaries.
- L5: database adapters create their own collection and drop it, so faults never touch existing data.
- R1: a refused setup is `inconclusive`; a failed readback or broken setup stays `invalid`.

## Phase M: lifecycle paths S8 and S9 (`lifecycle-s8-s9`)

- [x] M1 ADR-005, taxonomy and threat model
- [x] M2 `update`, `maintain`, `merge` and `inspect`, with four faults, in every reference adapter
- [x] M3 S8, S8b, S9, `also_allowed` and the check of stored access
- [x] M4 README and docs

## Ready for owner

In this order:

- [x] Merge the PRs in number order: #1, #2, #3, #4, #5, #6, #7, #8. Each is based on the one before it, so check that
      GitHub has retargeted the next PR to `main` before merging it.
- [x] Merge the launch PRs in number order, #9 to #18, with the same check. Done on 2026-12-22.
- [x] Decide whether to delete the merged branches. Deleted, with the `sprint-*` branches, on 2026-12-22.
- [x] Make the repository public. Badges, `pip install` from GitHub and the Action only work for others after that.
- [x] After that, switch the property tests in `.github/workflows/nightly.yml` back from weekly to nightly.
- [ ] After that, open the Colab and Codespaces links in the README once. They need a public repository.
- [ ] Configure a trusted publisher on PyPI for `release.yml`, then push the tag `v0.1.0`. Set the date in
      `CHANGELOG.md` first.
- [ ] Push a container image built from `Dockerfile`.
- [ ] Deploy the docs site (`uv run mkdocs build --strict`).
- [ ] Tag the Action `v0`.
- [ ] Review and publish `docs/blog/drafts/introducing-memcanary.md`.
- [ ] Choose a website or domain.
- [ ] Submit the promptfoo plugin: `integrations/promptfoo/upstream/HOW_TO_SUBMIT.md`.
- [ ] Render the demo GIF with [vhs](https://github.com/charmbracelet/vhs): `vhs assets/demo.tape`. Then show
      `assets/demo.gif` in the README instead of the text output.
- [x] Decide whether to approve `ipykernel` as a development dependency, to test the notebook with `nbclient`.
      Approved, and the notebook test uses it.
- [ ] Provide a model API key, to run the Letta and Cognee adapters with a real model.
- [ ] Provide a Zep API key, to test that adapter for real.
- [ ] Provide the MemLeak and PiSAs dataset files, to write their importers.
- [ ] Decide on the docs tool: Material for MkDocs announces its end of life for May 2027 and names Zensical as successor.
