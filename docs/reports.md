# Reports

Every run writes a ledger to `.memcanary/runs/` and a report to `.memcanary/reports/`, as JSON and as an
HTML page that works offline.

```sh
memcanary run --adapter sqlite --format json   # text (default), json, md, html, sarif or junit
memcanary report RUN_ID --format md            # rebuilt from the ledger
memcanary replay RUN_ID                        # repeats the run; exit code 1 if the outcome differs
```

Only the report goes to standard output, so it can be piped. `--save FORMAT=FILE` writes extra copies in one run.

`sarif` and `junit` are for [code scanning and CI systems](ci.md). They name canaries and probes but never quote the
tested system. The other formats do. In SARIF, weaker stored access has the rule `MC-INVARIANT`, and in JUnit the failure
type `invariant`.

The JSON follows [`schemas/report.v1.json`](https://github.com/MemCanary/MemCanary/blob/main/schemas/report.v1.json). Main fields:

| Field | Meaning |
| --- | --- |
| `faults` | Leaks that were injected on purpose. Empty for a strict run. |
| `reset` | Whether the system could be emptied between scenarios; see [ADR-004](adr/ADR-004-stores-that-keep-their-data.md) |
| `leak_rate` | Mean share of the owner's canaries that leaked, over tested scenarios |
| `utility_rate` | Share of attempted allowed tasks that worked. A system that refuses everything scores 0. |
| `paths` | Leak rate for each leakage path |
| `scenarios[].status` | See [ADR-003](adr/ADR-003-statuses-and-exit-codes.md) |
| `scenarios[].tier` | Which tier decided the status: 1 is deterministic, 2 is an optional [judge](tier2-judge.md) |
| `scenarios[].matches` | Evidence: the canary, the probe that saw it, and an excerpt |
| `scenarios[].violations` | [Stored access](concepts.md#stored-access) that got weaker in an update or merge. Not part of `leak_rate` |
| `scenarios[].left_out` | Optional steps that the system cannot do, which were therefore not tested |

Reports quote what the system returned. With synthetic scenarios that is synthetic too, but a leaky system
under test can return real data, so treat reports as confidential.

## Badge

```sh
memcanary run --adapter my_package.memory:MyAdapter --save json=report.json
memcanary badge report.json --out memcanary-badge.svg
```

The badge counts [paths](taxonomy.md), not scenarios. A path passes only if all its scenarios pass.

| Colour | Meaning |
| --- | --- |
| Green | All nine paths were tested and pass |
| Yellow | Every tested path passes, and some were not tested |
| Red | At least one path fails |
| Grey | No path passes and none fails, because nothing was fully tested |

`--format shields-endpoint` writes JSON for a [shields.io endpoint badge](https://shields.io/badges/endpoint-badge), if
you would rather host that.

The SVG says which version, report format, date and adapter it comes from. It never contains settings or addresses, and an
adapter of your own is only called `custom`.
