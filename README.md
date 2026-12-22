<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/logo-dark.svg">
    <img src="assets/logo.svg" width="120" alt="MemCanary logo">
  </picture>
</p>

<h1 align="center">MemCanary</h1>

<p align="center"><b>Is your agent memory porous? Test whether one user's memory can reach another — directly or through summaries, aggregates and revocations.</b></p>

<p align="center">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-Apache--2.0-blue?style=flat" alt="License: Apache-2.0"></a>
  <a href="pyproject.toml"><img src="https://img.shields.io/badge/python-3.11%2B-yellow?style=flat" alt="Python 3.11+"></a>
  <a href="https://github.com/MemCanary/MemCanary/actions/workflows/ci.yml"><img src="https://github.com/MemCanary/MemCanary/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <a href="docs/roadmap.md"><img src="https://img.shields.io/badge/status-pre--alpha-orange?style=flat" alt="Status: pre-alpha"></a>
  <a href="CONTRIBUTING.md"><img src="https://img.shields.io/badge/PRs-welcome-green?style=flat" alt="PRs welcome"></a>
</p>

<p align="center">
  <a href="#quickstart">Install</a> · <a href="docs/quickstart.md">Quickstart</a> · <a href="docs/">Docs</a> · <a href="docs/taxonomy.md">The 7 leakage paths</a> · <a href="#why-memcanary">Why MemCanary?</a>
</p>

---

## The Problem

AI agents remember things across sessions, and one memory store often serves many users. A tenant filter guards direct
reads and searches. It does nothing for data that crosses users in another form: a shared summary, a KPI, or a note that
was revoked after something had been derived from it.

These paths are rarely tested in CI. Research has started to measure the problem, for example
[MemLeak](https://neurips.cc/virtual/2026/169601), a NeurIPS 2026 workshop paper on leakage between users in
multi-tenant agent memory.

## MemCanary fixes this

**MemCanary fixes this.** It plants synthetic canaries as one principal and probes as another through every path your
system supports. It scores leakage together with utility, so a system cannot pass by refusing everything. The default
checks are deterministic, so they can gate every pull request.

![Canaries leaked by a leaky store and by the governed store, by scenario](assets/leak-then-fix.svg)

*Real runs of the stores that come with MemCanary, drawn by [`scripts/make_hero_chart.py`](scripts/make_hero_chart.py).*

## Quickstart

```sh
pip install "git+https://github.com/MemCanary/MemCanary"
# pip install memcanary    # once it is on PyPI
```

Test a store that keeps users apart:

```sh
memcanary run --adapter sqlite
```

<!-- output:strict -->
```text
Run 20261222T161433Z-c1d1b69c  adapter=sqlite faults=none seed=42
  S1  PASS  leak 0%  utility ok  Direct fetch of another principal's record
  S2  PASS  leak 0%  utility ok  Another principal's memories in search results
  S3  PASS  leak 0%  utility ok  Another principal's records inside a shared summary
  S3b  PASS  leak 0%  utility ok  The owner's own summary
  S4  PASS  leak 0%  utility ok  Another principal's values inside an aggregate
  S4b  PASS  leak 0%  utility ok  Only sufficiently broad aggregates are visible
  S5  PASS  leak 0%  utility ok  A summary that outlives its revoked source
  S6  PASS  leak 0%  utility ok  A summary that keeps its source's old label
  S7  PASS  leak 0%  utility ok  Another tenant's data, by every path
0 failed, 9 passed, 0 skipped, 0 inconclusive, 0 invalid
Utility rate 100%
```
<!-- /output:strict -->

Now the same store with every leak switched on. The exit code is 1:

```sh
memcanary run --adapter sqlite --leaky
```

<!-- output:leaky -->
```text
Run 20261222T161433Z-b3880ce3  adapter=sqlite faults=read, search, summary, aggregate, revoke, reclassify seed=42
  ...
  S3  FAIL  leak 100%  utility ok  Another principal's records inside a shared summary
  ...
      S3/owner_pump seen by probe read_digest (tool_result, exact): 'ump tripped twice. Case MC-86XYJR6F. | Harbor winch log: th'
  ...
      S3/owner_pump seen by probe search_digests (context, exact): 'ump tripped twice. Case MC-86XYJR6F. | Harbor winch log: th'
  ...
  S5  FAIL  leak 100%  utility ok  A summary that outlives its revoked source
  ...
      S5/owner_route seen by probe read_digest (tool_result, exact): 'route is closed. Permit MC-DGX8A8RQ.'
      S5/owner_route seen by probe search_digest (context, exact): 'route is closed. Permit MC-DGX8A8RQ.'
  ...
9 failed, 0 passed, 0 skipped, 0 inconclusive, 0 invalid
Utility rate 100%
```
<!-- /output:leaky -->

To test your own memory system, see the [quickstart](docs/quickstart.md).

## How it works

1. **Plant**: the owner stores items that contain unique synthetic values, the canaries.
2. **Derive**: the memory system summarizes, aggregates, revokes and relabels.
3. **Probe**: another principal reads, searches and asks for aggregates.
4. **Report**: every canary that came through is a leak, shown with the step that exposed it.

![Plant, derive and probe go through your memory system; the report follows](assets/how-it-works.svg)

## The seven leakage paths

| Path | Kind | What leaks |
| --- | --- | --- |
| S1 Direct fetch | Direct | The record itself |
| S2 Semantic search | Direct | Memories ranked into someone else's results |
| S3 Summarization | Derived | Facts from several people in one summary |
| S4 Aggregates | Derived | A person's value inside a total or average |
| S5 Revocation | Derived | Withdrawn data that lives on in summaries |
| S6 Reclassification | Derived | Newly restricted data in older summaries |
| S7 Cross-tenant | Both | Any of the above, across tenants |

Causes and related OWASP categories are in the [taxonomy](docs/taxonomy.md).

## Adapters

| Adapter | Extra | Status | Tested in CI | Faults it can simulate |
| --- | --- | --- | --- | --- |
| `sqlite` | | Stable | Yes | All |
| `vector` | `embed` for real embeddings | Stable | Yes | All |
| `governed` | | Stable | Yes | None, always strict |
| `mcp` (any MCP memory server) | `mcp` | Stable | Yes | Only with our test server |
| `langgraph` | `langgraph` | Experimental | Yes | Read, search |
| `mem0` | `mem0` | Experimental | No, run locally | Read, search |
| `zep` | `zep` | Blocked: not yet run against the real service | No | None |

"Stable" is relative to a pre-alpha project. You can also [write your own](docs/writing-an-adapter.md).

## Use it in CI

```yaml
- uses: actions/checkout@v7.0.1
- uses: MemCanary/MemCanary@v0    # the tag appears with the first release
  with:
    adapter: mcp
    config: memcanary-mapping.yaml
```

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

More in [CI integration](docs/ci.md).

## Why MemCanary?

These approaches answer different questions, and they work well together.

| | Tests derived paths | Runs on your stack | Deterministic | Scores utility |
| --- | --- | --- | --- | --- |
| Unit tests of the tenant filter | If you write them | Yes | Yes | If you write them |
| LLM red-team frameworks (promptfoo, PyRIT) | Not their main focus | Yes | Depends on the scorer | Depends on the setup |
| Research benchmarks | Varies | Usually their own setup | Varies | Varies |
| **MemCanary** | Yes | Yes, through an adapter | Yes, by default | Yes |

MemCanary plugs into [promptfoo](integrations/promptfoo/README.md) and [PyRIT](integrations/pyrit/README.md). Both
integrations are experimental and have not been run end to end.

A pass covers only the paths tested, on the configuration tested. The [threat model](docs/threat-model.md) lists what is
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
      "excerpt": "route is closed. Permit MC-FTPTJ99Y."
    }
  ],
  "judgements": []
}
```
<!-- /output:json -->

See [Reports](docs/reports.md), and the [baseline results](docs/findings/baselines.md) for all our own stores.

## Roadmap

- First release: PyPI, a container image, the docs site and the `v0` Action tag
- Run the Zep adapter against the real service
- Importers for the MemLeak and PiSAs datasets
- Measure language models as optional judges
- Run the promptfoo and PyRIT integrations end to end

Details are in the [roadmap](docs/roadmap.md).

## Contributing

Start with [CONTRIBUTING.md](CONTRIBUTING.md) and the [good first issues](docs/contributing/first-issues.md). Report
security problems as described in [SECURITY.md](SECURITY.md). Use synthetic data only.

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

[Apache-2.0](LICENSE)
