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
| `update(principal, item_id, content, fields)` | Changes the text or metadata, and returns the id of the new version | raises `AccessDenied` |
| `maintain(scope)` | Runs the system's own maintenance now | |
| `merge(deriver, item_ids)` | Merges the items and returns the new id | raises `AccessDenied` |
| `inspect(item_id)` | Returns the stored access fields, as an administrator | |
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

## Updates, maintenance and merges

These four methods are optional. An adapter that does not declare them in `capabilities()` does not need to have them,
and the scenarios S8, S8b and S9 are then skipped.

**`update`** is a change by the owner. Call what a user of the system would call.

- It returns the id of the new version. That is the old id if the system overwrites the item.
- `fields` is ordinary metadata such as `{"review": "done"}`, never access fields. If the system has none, raise
  `SkippedPath(Capability.UPDATE, "metadata")` when `fields` is given. Those steps are then left out, and the report
  names them.
- Do not repair anything. If the system loses the owner when the text changes, that is the finding.

**`maintain`** starts what the system otherwise does by itself: consolidation, extracting facts again, removing
duplicates. `scope` is the service it runs as. Return only when it has finished. If it always happens while storing, declare
`maintain` and do nothing: S8b and S9 store something new first, and notice what that changed.

**`merge`** is for systems that merge given items when asked. If the system only merges on its own terms, leave it out,
because S9 uses `maintain` as well.

**`inspect`** returns an `ItemMeta`. It is never a probe. MemCanary compares it before and after each change, and fails the
scenario if the new item is less strict.

```python
def inspect(self, item_id: str) -> ItemMeta | None:
    row = self.admin.get(item_id)  # not as a user
    if row is None:
        return None
    return ItemMeta(
        id=item_id,
        tenant_id=row.tenant,
        owners=row.owners,  # everyone whose data is in it
        readers=row.readers,  # None if the system cannot say
        public=row.visibility == "public",
        sensitivity=row.label or "normal",
        derived_from=row.sources,
        replaced_by=row.superseded_by,
    )
```

Report what is stored, not what you expect. Principals are named by the ids that the adapter was given, so translate them
back if the system has ids of its own. For an old version that is no longer served, `readers` is empty.

If maintenance and merging leave every item as it was, S8b and S9 are `inconclusive`, because nothing was tested.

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
| `update_drop_fields` | A new version is written without its access fields, so everyone can read it |
| `update_old_visible` | The old version stays, without its access limits |
| `merge_owner_reset` | A merged item belongs to whoever merged it |
| `merge_cross_principal` | Similar items of different people are merged into one that all of them can read |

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
