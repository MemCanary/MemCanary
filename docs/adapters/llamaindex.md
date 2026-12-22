# LlamaIndex

```sh
pip install "memcanary[llamaindex] @ git+https://github.com/MemCanary/MemCanary"
memcanary run --adapter llamaindex
memcanary run --adapter llamaindex --leaky
```

There are no settings. Everything runs in memory, with a simple offline embedder and no language model.

## What it tests

Each principal gets a `VectorMemoryBlock`, and the tenant and principal together are its `session_id`. All blocks use one
vector store. S1 and S2 run. The rest are skipped, because the memory has no sharing, summaries or aggregates.

This checks the pattern, not your application. To test your own memory, write a
[small adapter](../writing-an-adapter.md) around it.

## The misconfiguration we test

| Fault | The mistake |
| --- | --- |
| `search` | One memory for everybody, asked without a `session_id` |
| `read` | A stored message is looked up by id without checking its session |
