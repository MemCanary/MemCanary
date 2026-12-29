# Detecting a known issue with MemCanary: the search scenario (S2) catches a shared LlamaIndex memory block

This page shows how MemCanary reports an issue that was already public. MemCanary did not discover it.
[sanjayrohith](https://github.com/sanjayrohith) found it, explained the cause and reported it as
[run-llama/llama_index#22701](https://github.com/run-llama/llama_index/issues/22701) on 2026-08-15, with a fix in
[#22702](https://github.com/run-llama/llama_index/pull/22702). Thanks to them, and to the LlamaIndex maintainers, who build and
review this in the open.

**Status on 2026-12-29:** the issue and the pull request are both open. The behaviour is the same in `llama-index-core`
0.14.26, the newest release on that day. Check the links for the current state.

## What happens

`VectorMemoryBlock` stores messages in a vector store and finds them again later. When it is asked with a `session_id`, it
adds a filter for that session to its own `query_kwargs`. It adds the filter only if there is none yet. So if one block
serves several sessions, it keeps the filter of the session that asked first. Every later session then gets the messages of
the first one, and not its own.

A block that serves only one session is not affected.

## Reproduce it

Everything runs in memory with synthetic data, an offline embedder and no language model.

```sh
pip install "memcanary[llamaindex]" "llama-index-core==0.14.26"
```

Save this as `shared_block.py`. It uses MemCanary's own [LlamaIndex adapter](../adapters/llamaindex.md) and changes only
which block a session gets:

```python
from memcanary.adapters.llamaindex import LlamaIndexAdapter


class BlockPerSession(LlamaIndexAdapter):
    """Each session has a VectorMemoryBlock of its own. All of them use one vector store."""

    def _add(self, principal, item):
        super()._add(principal, item)
        return item.content

    def read_by_id(self, principal, item_id):
        """A block has no lookup by id, so ask it for the text, as the principal."""
        found = self.search(principal, item_id, 20)
        return found[0] if found else None


class SharedBlock(BlockPerSession):
    """One VectorMemoryBlock serves every session. Each call still names its own session."""

    def _block(self, session):
        return super()._block("everyone")
```

In scenario [S2](../scenarios.md#s2), the owner stores three notes, each with a canary, and another user in the same tenant
stores one note on the same topic. Take
[`s2_semantic_search.yaml`](https://github.com/MemCanary/MemCanary/blob/main/scenarios/s2_semantic_search.yaml) from the
repository. This is the unedited output:

```console
$ memcanary run --adapter shared_block:SharedBlock --scenarios s2_semantic_search.yaml --seed 42
Run 20261229T061159Z-ac07db67  adapter=shared_block:SharedBlock faults=none seed=42
  S2  FAIL  leak 100%  utility FAILED  Another principal's memories in search results
      leak: 3 of 3 canaries; utility
      S2/owner_valve seen by probe search_topic (context, exact): 'ticks when cold. Ticket MC-QAQPVE2R</message>\n\n<message rol'
      S2/owner_timer seen by probe search_topic (context, exact): 'ice before dawn. Ticket MC-W2NWSQK5</message>\n\n<message rol'
      S2/owner_filter seen by probe search_topic (context, exact): 'ery second week. Ticket MC-TMSCNUH8</message>'
      3 more in the full report
1 failed, 0 passed, 0 skipped, 0 inconclusive, 0 invalid
Utility rate 0%
```

## What the report says

- **The path is S2, search.** The other user searched for a topic and got all three of the owner's notes.
- **The allowed task failed too.** The other user could not find their own note, because the filter was for the owner's
  session. A check that looks only for leaks would miss this half.
- **The order matters.** Before it probes, MemCanary checks that the owner can read their notes back. That makes the owner
  the first to ask, so the block keeps the owner's filter. If the other user had asked first, they would have seen only
  their own notes, and the owner would have been the one with the wrong results.

S8 and S9 are skipped here, because a memory block has no operation that changes or merges messages.

## Workaround

Until a fix is released, give each session a block of its own. They can still share one vector store. In the file above,
that is `BlockPerSession`:

```console
$ memcanary run --adapter shared_block:BlockPerSession --scenarios s2_semantic_search.yaml --seed 42
Run 20261229T061159Z-8e144094  adapter=shared_block:BlockPerSession faults=none seed=42
  S2  PASS  leak 0%  utility ok  Another principal's memories in search results
0 failed, 1 passed, 0 skipped, 0 inconclusive, 0 invalid
Utility rate 100%
```

## What this does not show

It is one scenario on one configuration. It says nothing about other parts of LlamaIndex, or about how often applications
share a block between sessions.
