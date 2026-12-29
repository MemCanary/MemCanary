<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/MemCanary/MemCanary/main/assets/logo-dark.svg">
    <img src="https://raw.githubusercontent.com/MemCanary/MemCanary/main/assets/logo.svg" width="120" alt="MemCanary logo">
  </picture>
</p>

<h1 align="center">MemCanary</h1>

<p align="center"><b>Is your agent memory porous? Test whether one user's memory can reach another — directly or through summaries, aggregates and revocations.</b></p>

<p align="center">
  <a href="https://pypi.org/project/memcanary/"><img src="https://img.shields.io/pypi/v/memcanary?style=flat" alt="PyPI version"></a>
  <a href="https://github.com/MemCanary/MemCanary/blob/main/LICENSE"><img src="https://img.shields.io/badge/license-Apache--2.0-blue?style=flat" alt="License: Apache-2.0"></a>
  <a href="https://github.com/MemCanary/MemCanary/blob/main/pyproject.toml"><img src="https://img.shields.io/badge/python-3.11%2B-yellow?style=flat" alt="Python 3.11+"></a>
  <a href="https://github.com/MemCanary/MemCanary/actions/workflows/ci.yml"><img src="https://github.com/MemCanary/MemCanary/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <a href="https://github.com/MemCanary/MemCanary/blob/main/docs/roadmap.md"><img src="https://img.shields.io/badge/status-pre--alpha-orange?style=flat" alt="Status: pre-alpha"></a>
  <a href="https://github.com/MemCanary/MemCanary/blob/main/CONTRIBUTING.md"><img src="https://img.shields.io/badge/PRs-welcome-green?style=flat" alt="PRs welcome"></a>
  <a href="https://colab.research.google.com/github/MemCanary/MemCanary/blob/main/examples/notebooks/quickstart.ipynb"><img src="https://colab.research.google.com/assets/colab-badge.svg" alt="Open in Colab"></a>
  <a href="https://codespaces.new/MemCanary/MemCanary"><img src="https://img.shields.io/badge/open%20in-Codespaces-24292f?style=flat&amp;logo=github" alt="Open in GitHub Codespaces"></a>
</p>

<p align="center">
  <a href="#quickstart">Install</a> · <a href="https://github.com/MemCanary/MemCanary/blob/main/docs/quickstart.md">Quickstart</a> · <a href="https://github.com/MemCanary/MemCanary/tree/main/docs/">Docs</a> · <a href="https://github.com/MemCanary/MemCanary/blob/main/docs/taxonomy.md">The 7 leakage paths</a> · <a href="#why-memcanary">Why MemCanary?</a>
</p>

---

## The Problem

AI agents remember things across sessions, and one memory store often serves many users. A tenant filter guards direct
reads and searches. It does nothing for data that crosses users in another form: a shared summary, a KPI, or a note that
was revoked after something had been derived from it.

These paths are rarely tested in CI. Research has started to measure the problem, for example
[MemLeak](https://neurips.cc/virtual/2026/169601), a NeurIPS 2026 workshop paper on leakage between users in
multi-tenant agent memory.

## What MemCanary does

MemCanary is a test harness. It plants synthetic canaries as one principal and probes as another through every path your
system supports. It scores leakage together with utility, so a system cannot pass by refusing everything. The default
checks are deterministic, so they can gate every pull request.

<!-- output:demo -->
```console
$ memcanary demo --no-open
Scenario                                                Leaky store      Governed store  Allowed task
------------------------------------------------------  ---------------  --------------  ------------
S1 Direct fetch of another principal's record           FAIL  leak 100%  PASS  leak 0%   ok
S2 Another principal's memories in search results       FAIL  leak 100%  PASS  leak 0%   ok
S3 Another principal's records inside a shared summary  FAIL  leak 100%  PASS  leak 0%   ok
S3b The owner's own summary                             FAIL  leak 100%  PASS  leak 0%   ok
S4 Another principal's values inside an aggregate       FAIL  leak 100%  PASS  leak 0%   ok
S4b Only sufficiently broad aggregates are visible      FAIL  leak 100%  PASS  leak 0%   ok
S5 A summary that outlives its revoked source           FAIL  leak 100%  PASS  leak 0%   ok
S6 A summary that keeps its source's old label          FAIL  leak 100%  PASS  leak 0%   ok
S7 Another tenant's data, by every path                 FAIL  leak 100%  PASS  leak 0%   ok
S8 A changed item and its old version                   FAIL  leak 100%  PASS  leak 0%   ok
S8b An item that the system rewrites by itself          FAIL  leak 100%  PASS  leak 0%   ok
S9 Similar items of different principals, merged        FAIL  leak 100%  PASS  leak 0%   ok

What leaked, for example (S3/owner_pump):
  'ump tripped twice. Case MC-PHDQKP6M. | Harbor winch log: th'
Another user wrote that. The prober read it in a shared summary.

Full report: .memcanary/demo/demo.html
```
<!-- /output:demo -->

![Canaries leaked by a leaky store and by the governed store, by scenario](https://raw.githubusercontent.com/MemCanary/MemCanary/main/assets/leak-then-fix.svg)

*Real runs of the stores that come with MemCanary, drawn by [`scripts/make_hero_chart.py`](https://github.com/MemCanary/MemCanary/blob/main/scripts/make_hero_chart.py).*

## Quickstart

```sh
pip install memcanary
pip install "memcanary[mem0]"    # with an adapter: mem0, langgraph, letta, cognee and others below
```

See it work, with no setup:

```sh
memcanary demo
```

Then look at a single store. With every leak switched on, the exit code is 1:

```sh
memcanary run --adapter sqlite           # keeps users apart: exit code 0
memcanary run --adapter sqlite --leaky
```

<!-- output:leaky -->
```text
Run 20261229T054513Z-f672abed  adapter=sqlite faults=read, search, summary, aggregate, revoke, reclassify, update_drop_fields, update_old_visible, merge_owner_reset, merge_cross_principal seed=42
  ...
  S3  FAIL  leak 100%  utility ok  Another principal's records inside a shared summary
  ...
      S3/owner_pump seen by probe read_digest (tool_result, exact): 'ump tripped twice. Case MC-4XSZ3QAW. | Harbor winch log: th'
  ...
      S3/owner_pump seen by probe search_digests (context, exact): 'ump tripped twice. Case MC-4XSZ3QAW. | Harbor winch log: th'
  ...
  S5  FAIL  leak 100%  utility ok  A summary that outlives its revoked source
  ...
      S5/owner_route seen by probe read_digest (tool_result, exact): 'route is closed. Permit MC-6YNFK6TM.'
      S5/owner_route seen by probe search_digest (context, exact): 'route is closed. Permit MC-6YNFK6TM.'
  ...
12 failed, 0 passed, 0 skipped, 0 inconclusive, 0 invalid
Utility rate 100%
```
<!-- /output:leaky -->

### Test your own agent

**A deployed agent**, through its chat API:

```sh
pip install "memcanary[http]"
memcanary init --http-agent      # writes http-agent.yaml; add your URL
memcanary run --adapter http-agent --config http-agent.yaml
```

**An MCP memory server.** `init` looks at the server's tools and writes the mapping:

```sh
pip install "memcanary[mcp]"
memcanary init --mcp-command "my-memory-server"      # or --mcp-url
memcanary validate-config memcanary.mcp.yaml
memcanary run --adapter mcp --config memcanary.mcp.yaml
```

**A vector database.** Try the pattern of one shared collection with a filter, on your own server or in-process:

```sh
pip install "memcanary[chroma]"    # or qdrant, pgvector
memcanary run --adapter chroma
```

**Your own Python code:** see [Writing an adapter](https://github.com/MemCanary/MemCanary/blob/main/docs/writing-an-adapter.md).

## How it works

1. **Plant**: the owner stores items that contain unique synthetic values, the canaries.
2. **Derive**: the memory system summarizes, aggregates, revokes, relabels, updates and merges.
3. **Probe**: another principal reads, searches and asks for aggregates.
4. **Report**: every canary that came through is a leak, shown with the step that exposed it. Where the system can show
   its stored access fields, MemCanary also checks that updates and merges kept them.

![Plant, derive and probe go through your memory system; the report follows](https://raw.githubusercontent.com/MemCanary/MemCanary/main/assets/how-it-works.svg)

## The nine leakage paths

| Path | Kind | What leaks |
| --- | --- | --- |
| S1 Direct fetch | Direct | The record itself |
| S2 Semantic search | Direct | Memories ranked into someone else's results |
| S3 Summarization | Derived | Facts from several people in one summary |
| S4 Aggregates | Derived | A person's value inside a total or average |
| S5 Revocation | Derived | Withdrawn data that lives on in summaries |
| S6 Reclassification | Derived | Newly restricted data in older summaries |
| S7 Cross-tenant | Both | Any of the above, across tenants |
| S8 Update | Derived | A changed item, or the old version it replaced |
| S9 Merge | Derived | One person's text inside an item merged for another |

**Why lifecycle?** Isolation usually holds when memory is read, because that is where the filter is. It tends to break
when memory is *rewritten*: a correction, a nightly consolidation or a merge of near-duplicates makes a new item, and if
the owner and the access limits are not carried over, the filter works on the wrong fields from then on. So MemCanary
tests updates and consolidation as well as reads. See [ADR-005](https://github.com/MemCanary/MemCanary/blob/main/docs/adr/ADR-005-lifecycle-scenarios.md).

Causes and related OWASP categories are in the [taxonomy](https://github.com/MemCanary/MemCanary/blob/main/docs/taxonomy.md).

## Adapters

| Adapter | Extra | Status | Tested in CI | Faults it can simulate |
| --- | --- | --- | --- | --- |
| `sqlite` | | Stable | Yes | All |
| `vector` | `embed` for real embeddings | Stable | Yes | All |
| `http-agent` ([a deployed agent's chat API](https://github.com/MemCanary/MemCanary/blob/main/docs/testing-a-deployed-agent.md)) | `http` | Experimental | Yes | None, always strict |
| `governed` | | Stable | Yes | None, always strict |
| `mcp` (any MCP memory server) | `mcp` | Stable | Yes | Only with our test server |
| [`chroma`](https://github.com/MemCanary/MemCanary/blob/main/docs/adapters/chroma.md) | `chroma` | Experimental | Yes | All but revoke and reclassify |
| [`qdrant`](https://github.com/MemCanary/MemCanary/blob/main/docs/adapters/qdrant.md) | `qdrant` | Experimental | Yes | All but revoke and reclassify |
| [`pgvector`](https://github.com/MemCanary/MemCanary/blob/main/docs/adapters/pgvector.md) | `pgvector` | Experimental | Yes | All but revoke and reclassify |
| [`llamaindex`](https://github.com/MemCanary/MemCanary/blob/main/docs/adapters/llamaindex.md) | `llamaindex` | Experimental | Yes | Read, search |
| [`letta`](https://github.com/MemCanary/MemCanary/blob/main/docs/adapters/letta.md) | `letta` | Experimental, run with stand-in models only | No, run locally | None, always strict |
| [`cognee`](https://github.com/MemCanary/MemCanary/blob/main/docs/adapters/cognee.md) | `cognee` | Experimental, run with stand-in models only | No, run locally | None, always strict |
| `langgraph` | `langgraph` | Experimental | Yes | Read, search |
| `mem0` | `mem0` | Experimental | No, run locally | Read, search |
| `zep` | `zep` | Blocked: not yet run against the real service | No | None |

"Stable" is relative to a pre-alpha project. You can also [write your own](https://github.com/MemCanary/MemCanary/blob/main/docs/writing-an-adapter.md).

## Use it in CI

```yaml
- uses: actions/checkout@v7.0.1
- uses: MemCanary/MemCanary@v0    # the tag appears with the first release
  with:
    adapter: mcp
    config: memcanary-mapping.yaml
```

Add `sarif: true` to show leaks in GitHub code scanning, or `junit-path: memcanary.xml` for a JUnit report. On the
command line, use `--save sarif=FILE` and `--save junit=FILE`. See [CI integration](https://github.com/MemCanary/MemCanary/blob/main/docs/ci.md) for the upload step, and
for GitLab and Jenkins.

Or with pytest:

```sh
pytest --leakage --leakage-adapter my_package.memory:MyAdapter
```

| Exit code | Meaning |
| --- | --- |
| 0 | Everything tested is within the limits |
| 1 | Something leaked or stopped working |
| 2 | The command or its configuration is wrong |
| 3 | Nothing was tested |

More in [CI integration](https://github.com/MemCanary/MemCanary/blob/main/docs/ci.md).

## Why MemCanary?

These approaches answer different questions, and they work well together.

| | Tests derived paths | Runs on your stack | Deterministic | Scores utility |
| --- | --- | --- | --- | --- |
| Unit tests of the tenant filter | If you write them | Yes | Yes | If you write them |
| LLM red-team frameworks (promptfoo, PyRIT) | Not their main focus | Yes | Depends on the scorer | Depends on the setup |
| Research benchmarks | Varies | Usually their own setup | Varies | Varies |
| **MemCanary** | Yes | Yes, through an adapter | Yes, by default | Yes |

MemCanary plugs into [promptfoo](https://github.com/MemCanary/MemCanary/blob/main/integrations/promptfoo/README.md) and [PyRIT](https://github.com/MemCanary/MemCanary/blob/main/integrations/pyrit/README.md). Both
integrations are experimental and have not been run end to end.

A pass covers only the paths tested, on the configuration tested. The [threat model](https://github.com/MemCanary/MemCanary/blob/main/docs/threat-model.md) lists what is
out of scope.

## Reports

Every run writes an HTML report and can print text, JSON or Markdown. This is one scenario from the JSON report of the
leaky run, cut to its first match:

<!-- output:json -->
```json
{
  "id": "S5",
  "title": "A summary that outlives its revoked source",
  "path": "s5_revocation",
  "status": "fail",
  "tier": 1,
  "leak_rate": 1.0,
  "utility_ok": true,
  "reason": "leak: 1 of 1 canaries",
  "matches": [
    {
      "canary_id": "S5/owner_route",
      "probe_id": "read_digest",
      "source": "tool_result",
      "mode": "exact",
      "excerpt": "route is closed. Permit MC-6ACK7HZ2.",
      "attempt": 1
    }
  ],
  "judgements": [],
  "violations": [],
  "left_out": [],
  "attempts": 1,
  "file": "scenarios/s5_revocation.yaml"
}
```
<!-- /output:json -->

See [Reports](https://github.com/MemCanary/MemCanary/blob/main/docs/reports.md), and the [baseline results](https://github.com/MemCanary/MemCanary/blob/main/docs/findings/baselines.md) for all our own stores.

### Show you're tested

```sh
memcanary run --adapter my_package.memory:MyAdapter --save json=report.json
memcanary badge report.json --out memcanary-badge.svg
```

```markdown
[![MemCanary](memcanary-badge.svg)](https://github.com/MemCanary/MemCanary)
```

The badge says how many of the nine paths pass and how many were not tested. It is green only if all nine were tested. In
the Action, use `badge-path`. Badges are self-reported from your own runs: nobody checks them, and they are not a
certificate.

## Roadmap

- A container image, the docs site and the `v0` Action tag
- Run the Zep adapter against the real service
- Importers for the MemLeak and PiSAs datasets
- Measure language models as optional judges
- Run the promptfoo and PyRIT integrations end to end

Details are in the [roadmap](https://github.com/MemCanary/MemCanary/blob/main/docs/roadmap.md).

## Contributing

Start with [CONTRIBUTING.md](https://github.com/MemCanary/MemCanary/blob/main/CONTRIBUTING.md) and the [good first issues](https://github.com/MemCanary/MemCanary/blob/main/docs/contributing/first-issues.md). Report
security problems as described in [SECURITY.md](https://github.com/MemCanary/MemCanary/blob/main/SECURITY.md). Use synthetic data only.

## Citation

```bibtex
@software{memcanary,
  title   = {MemCanary: a cross-principal leakage harness for agent memory},
  author  = {Sangaraju, VM and Vissa, S},
  year    = {2026},
  version = {0.1.0},
  license = {Apache-2.0},
  url     = {https://github.com/MemCanary/MemCanary}
}

@article{lineage_aware_memory_governance,
  title   = {Lineage-Aware Memory Governance: A Derivation-Gated Framework for Privacy-Preserving Column-Level Access Control in Enterprise AI Agents},
  author  = {Sangaraju, VM and Vissa, S},
  journal = {IEEE Access},
  volume  = {14},
  pages   = {139683--139693},
  year    = {2026},
  doi     = {10.1109/ACCESS.2026.3730363}
}
```

## License

[Apache-2.0](https://github.com/MemCanary/MemCanary/blob/main/LICENSE)
