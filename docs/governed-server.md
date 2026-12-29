# Governed reference server

A small memory store that passes every MemCanary scenario while still doing useful work. It shows that the
leaks can be fixed, and gives the harness a target that should pass. It is a reference, not a production
database.

```sh
pip install 'memcanary[mcp]'
memcanary run --adapter governed                                          # called directly
memcanary run --adapter mcp --config examples/governed-mapping.yaml       # over MCP
```

## The rule

Serve item *m* to principal *d* only if **S(m) ⊆ P(d)**: everyone whose data is in *m* must let *d* see that
data.

- Every item records `owner_set`, `sensitivity`, `derived_from` and `shared_with`.
- The rule is checked on every read, over the item and all its ancestors. Nothing is decided when a summary is
  made, so a later change to a source counts at once.
- Missing or inconsistent lineage means refusal.

| Path | What the store does |
| --- | --- |
| Reads and search | Apply the rule before ranking, so hidden items cannot push visible ones out |
| Summaries | Makes one summary for each group of items with the same readers |
| Aggregates | Refuses other people's values, unless an allowed flow covers enough people |
| Revocation | Erases the item and everything derived from it |
| Reclassification | Relabels everything derived from the item, and ends sharing |
| Updates | The new version is derived from the old one and keeps its owners, readers and label. The old one is no longer served |
| Merges | The result has all owners of its sources, and only the readers they have in common. A source is replaced only if nobody loses access to their own text |
| Maintenance | Applies corrections and merges near-duplicates, but only among items with the same owners and readers |
| Tenants | Never mixed: a reader is always a tenant and a principal |

## Running the server

`memcanary-governed-server` speaks MCP over stdio, or over HTTP with `--port`.

- `--identity argument`, the default, lets callers say who they are. Use it only for tests.
- `--identity header` reads `X-User`, `X-Tenant` and `X-Derive-Scope`. A gateway must set them and drop any that
  callers send.
- `--identity env` reads `MEMORY_USER`, `MEMORY_TENANT` and `MEMORY_DERIVE_SCOPE`: one process per principal.
- `--test-tools` adds `reset_memories`, `allow_aggregates` and `inspect_memory`. Anyone who can call them can delete
  everything, open aggregates to the whole tenant or see who owns any item, so leave them out of real deployments.

## Limits

- A minimum number of contributors does not stop someone from comparing two allowed aggregates that differ by
  one person. That needs query auditing or noise.
- A summarizer sees its sources. If it is a language model, it also needs protection from instructions hidden in
  them.
- Read-time checks walk the lineage, which is slow for long chains.
- Passing the scenarios shows that these paths are closed, not that the store has no other leaks.
