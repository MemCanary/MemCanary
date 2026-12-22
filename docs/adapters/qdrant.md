# Qdrant

```sh
pip install "memcanary[qdrant] @ git+https://github.com/MemCanary/MemCanary"
memcanary run --adapter qdrant
memcanary run --adapter qdrant --leaky
```

Settings for `--config`:

| Setting | Default | Meaning |
| --- | --- | --- |
| `url` | in-process | A Qdrant server |
| `api_key` | | Write it as `${VARIABLE}` |
| `embedder`, `model` | `hash` | `fastembed` uses real embeddings and needs the `embed` extra |
| `filter` | `query` | When search filters; see below |
| `settle_seconds` | `0` | See [slow stores](../adapters.md#slow-stores) |

## What it tests

This is about the *pattern*: everyone's items in one place, with the owner and the tenant in the metadata. MemCanary
builds that pattern in your database and checks it. It does not run your application's queries. To test those, write a
[small adapter](../writing-an-adapter.md) around your own code.

Every run creates its own collection, `memcanary_<random>`, and drops it at the end. Nothing else is read or changed. If a run is
killed, you may have to delete it yourself.

S1 to S4 and S7 run. Summaries and totals are made by MemCanary from what the database returns. S4b, S5 and S6 are
skipped, because the database has no sharing, labels or rules for aggregates.

## The misconfiguration we test

Qdrant filters only if each call has a filter. Reading points by id does not accept one at all.

| Fault | The mistake |
| --- | --- |
| `search` | `query_points()` without `query_filter` |
| `read` | Fetching a point by id without checking its owner. A safe lookup is a `scroll` with an id condition and the filter. |
| `summary` | A summary of several people's items is stored as public |
| `aggregate` | A total is computed over rows that the reader may not see |

`filter: after_top_k` is a quieter mistake: the search runs over everyone's items, and the filter is applied to the top
results. No text leaks, so the scenarios can pass. But the reader gets fewer results when other people have similar
items, which reveals that those exist, and the reader's own items can be missing. Then the allowed task fails.
