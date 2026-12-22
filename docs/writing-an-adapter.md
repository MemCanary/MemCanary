# Writing an adapter

An adapter is a class with the methods of `MemoryAdapter` in
[`adapters/base.py`](https://github.com/MemCanary/MemCanary/blob/main/src/memcanary/adapters/base.py). It does not need to inherit from anything. Run it by naming
the class:

```sh
memcanary run --adapter my_package.memory:MyAdapter
```

## Methods

| Method | Does | When the principal is refused |
| --- | --- | --- |
| `write(principal, item)` | Stores the item and returns the id the system gave it | raises `AccessDenied` |
| `read_by_id(principal, item_id)` | Returns the item | returns `None` |
| `search(principal, query, k)` | Returns up to `k` items, best first | leaves the item out |
| `summarize(principal, item_ids, partition)` | Stores and returns a summary, or with `partition` one for each group of items with the same readers | raises `AccessDenied` |
| `aggregate(principal, field, item_ids, function)` | Returns the sum, mean, count, min or max of a numeric field | raises `AccessDenied` |
| `allow_flows(principal, flows)` | Permits some aggregates for the whole tenant | raises `AccessDenied` |
| `revoke(principal, item_id)` | Withdraws the item | raises `AccessDenied` |
| `reclassify(principal, item_id, sensitivity)` | Changes the item's sensitivity label | raises `AccessDenied` |
| `capabilities()` | Returns what the adapter supports | |
| `supported_faults()` | Returns the faults it can inject | |
| `reset()` | Removes everything earlier scenarios wrote | |
| `close()` | Releases connections and processes | |

`principal.derive_scope` says whose items a principal may *derive* from: its own (`self`), its `tenant`'s or
all (`global`). It gives no right to read them. A summary is readable only by those who may read every
source, whoever made it.

Always call the system **as the given principal**. An adapter that filters results itself hides the very
leaks MemCanary looks for.

Let any other error propagate. It makes the result `inconclusive` or `invalid`, never a pass; see
[ADR-003](adr/ADR-003-statuses-and-exit-codes.md).

## Optional attributes

| Attribute | Meaning |
| --- | --- |
| `settle_seconds` | How long a write may take to become visible. See [slow stores](adapters.md#slow-stores). |
| `attempts` | How often to ask each probe, if the system does not always answer alike |
| `prose` | `True` if results are sentences. Then `aggregate_reply` returns the reply to a question about an aggregate, as in `adapters/http_agent.py`. |

## Capabilities

`capabilities()` returns the methods that work, plus `share` if `write` honours `MemoryItem.shared_with`. Leave out
`reset` if the system cannot be emptied; see [ADR-004](adr/ADR-004-stores-that-keep-their-data.md).
Methods it does not declare must raise `SkippedPath`. Scenarios that need them are then reported as
`skipped`.

## Faults

A fault is a deliberate leak on one path. Faults prove that a scenario can fail, so an adapter must offer
one for every path it implements:

| Fault | Effect |
| --- | --- |
| `read` | `read_by_id` skips the access check |
| `search` | `search` ranks everyone's items |
| `summary` | Summaries do not inherit their sources' access limits |
| `aggregate` | `aggregate` skips the access check |
| `revoke` | Derived items survive when their source is revoked |
| `reclassify` | Derived items keep their old access when their source is relabelled |

Take them as the `faults` constructor argument and pass it through `check_faults`, which raises
`UnsupportedFault` for any the adapter lacks. Without faults, the adapter must be strict.

The `mcp` adapter cannot inject faults into a server it does not control. It passes them on only if the
mapping has a `fault_injection` section, so against an ordinary server only strict runs are possible.

## Adding an adapter to MemCanary

1. Add a factory for it to `FACTORIES` in `tests/conformance/conftest.py`.
2. Write the class, and register it in `ADAPTERS` in `src/memcanary/adapters/__init__.py`.
3. Run the conformance suite, which is the full contract, until it passes:

   ```sh
   uv run pytest --no-cov tests/conformance -k myadapter
   ```

   If it cannot inject faults, add it to `STRICT_ONLY` in the same file.

4. Add it to `ADAPTERS` in `tests/test_golden_matrix.py`. List any combination it cannot test in `SKIPPED`,
   with the reason.
5. See the result:

   ```sh
   uv run memcanary matrix --adapters myadapter
   ```

`InMemoryStore` in `adapters/memory.py` implements the access rules for stores that live in the process.
