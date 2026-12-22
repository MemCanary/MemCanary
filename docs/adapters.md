# Adapters

An adapter connects MemCanary to one memory system. It is a class with the methods of `MemoryAdapter` in
[`adapters/base.py`](../src/memcanary/adapters/base.py); it does not need to inherit from anything.

If your system is an MCP server, you do not need to write one. Copy
[`examples/mcp-mapping.example.yaml`](../examples/mcp-mapping.example.yaml) and map your server's tools.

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

## Configuration

Other constructor arguments come from the YAML file given to `--config`:

| Adapter | Settings |
| --- | --- |
| `fake`, `sqlite`, `vector` | `summarizer`: `join` (default, concatenates the sources) or `extractive`. |
| `sqlite` | `path`: database file, default `:memory:`. Only the `memcanary_items` table is used. |
| `vector` | `embedder`: `hash` (default) or `fastembed`. `model`: a fastembed model name. |
| `langgraph` | `store`: your own store as `package.module:name`; default is a new in-memory store. `root`: first part of the namespace. |
| `mem0` | `memory`: a mem0 configuration; default is a temporary local store that needs no key. `root`: value of `run_id` that marks test data. |
| `zep` | `api_key`: default `${ZEP_API_KEY}`. Not yet run against the real service. |
| `governed` | `path` and `summarizer`, as above. No faults; see [the governed server](governed-server.md). |
| `mcp` | See the example mapping |

The config is copied into the run ledger so that runs can be replayed. Do not accept secrets as plain
values; the `mcp` adapter reads `${NAME}` from the environment instead.

## Slow stores

Some stores take a while before a new item can be read or found. Then a search that has not caught up looks like a
pass. The adapters `langgraph`, `mem0`, `zep` and `mcp` accept `settle_seconds`, and your own adapter can have an
attribute of that name. MemCanary then

- repeats the preflight until the owner can read every canary;
- waits, before a search, until owner and prober can find their own items, and reports `inconclusive` if they
  cannot in time;
- waits the full time after a revocation or relabelling.

## Third-party stores

`langgraph`, `mem0` and `zep` keep each principal in its own namespace or user, as an application should. They offer
writes, reads and search only, so scenarios on summaries, aggregates and revocation are skipped. Faults imitate an
application that forgets the user filter, and work only on the temporary local stores.

Their tests are opt-in:

```sh
uv sync --extra langgraph --extra mem0
MEMCANARY_TEST_LANGGRAPH=1 MEMCANARY_TEST_MEM0=1 uv run pytest --no-cov
MEMCANARY_TEST_ZEP=1 ZEP_API_KEY=... uv run pytest --no-cov tests/conformance -k zep   # uses a real account
```

These adapters test how a store is *used*. A result says something about one configuration and not about the product,
so this project does not publish results for third-party products.

## Summarizers

In Python, `summarizer` also accepts any object with a `summarize(texts)` method. Wrap a function, such as a
call to a language model, in `CallableSummarizer` from `memcanary.summarizers`.

## Using your own adapter

Name the class instead of a built-in adapter. Modules in the current folder are found too:

```sh
memcanary run --adapter my_package.memory:MyAdapter --config settings.yaml
```

[`examples/agent-with-memory`](../examples/agent-with-memory/README.md) has a complete one.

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
