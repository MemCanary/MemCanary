# Adapters

An adapter connects MemCanary to one memory system. Choose one with `--adapter`:

| Adapter | Tests | Extra to install | Paths |
| --- | --- | --- | --- |
| `sqlite` | A SQLite store, in memory or in a file | | All |
| `vector` | An in-process vector store | `embed` for real embeddings | All |
| `mcp` | Any MCP memory server | `mcp` | Those you map |
| `http-agent` | A deployed agent, [through its chat API](testing-a-deployed-agent.md) | `http` | S1 to S4 and S7; S5, S6, S8 and S9 if you set them up |
| `governed` | The [governed reference store](governed-server.md) | | All |
| `chroma` | [Chroma](adapters/chroma.md) | `chroma` | S1 to S4, S7 to S9 |
| `qdrant` | [Qdrant](adapters/qdrant.md) | `qdrant` | S1 to S4, S7 to S9 |
| `pgvector` | [PostgreSQL with pgvector](adapters/pgvector.md) | `pgvector` | S1 to S4, S7 to S9 |
| `llamaindex` | [LlamaIndex](adapters/llamaindex.md) vector memory | `llamaindex` | S1, S2 |
| `letta` | [Letta](adapters/letta.md) archival memory | `letta` | S1, S2 |
| `cognee` | [Cognee](adapters/cognee.md) datasets | `cognee` | S1, S2 |
| `langgraph` | LangGraph stores | `langgraph` | S1, S2 |
| `mem0` | The open-source mem0 `Memory` | `mem0` | S1, S2 |
| `zep` | Zep Cloud. Not yet run against the real service. | `zep` | S1, S2 |
| `fake` | MemCanary itself | | All |

If your system is an MCP server, let [`memcanary init`](#mcp-servers) write its config.
Otherwise, see [Writing an adapter](writing-an-adapter.md).

## MCP servers

```sh
memcanary init --mcp-command "my-memory-server --port 0"
memcanary init --mcp-url https://memory.example/mcp --mcp-header 'Authorization=Bearer ${MEMORY_TOKEN}'
```

This connects to the server, lists its tools and guesses what each one does from its name, description and arguments.
It writes `memcanary.mcp.yaml` with a comment for every guess, and says which scenarios will run.

- If a guess is weak, it asks you. With `--yes`, it writes the guess as a `TODO` comment instead.
- It **never** maps a tool that deletes everything, because MemCanary would call it before each scenario. If the server
  holds only test data, you can uncomment it.
- If no argument looks like a user, you have to say how the server learns who is acting.

`memcanary validate-config memcanary.mcp.yaml` compares the file with the server's tools. With `--probe-write`, it also
stores a test item and reads it back. It works for `http-agent` configs too.

All settings are explained in the
[example mapping](https://github.com/MemCanary/MemCanary/blob/main/examples/mcp-mapping.example.yaml).

## Using your own adapter

Name the class instead of a built-in adapter. Modules in the current folder are found too:

```sh
memcanary run --adapter my_package.memory:MyAdapter --config settings.yaml
```

[`examples/agent-with-memory`](https://github.com/MemCanary/MemCanary/blob/main/examples/agent-with-memory/README.md) has a complete one.

## Configuration

Other constructor arguments come from the YAML file given to `--config`:

| Adapter | Settings |
| --- | --- |
| `fake`, `sqlite`, `vector` | `summarizer`: `join` (default, concatenates the sources) or `extractive`. |
| `sqlite` | `path`: database file, default `:memory:`. Only the `memcanary_items` table is used. |
| `vector` | `embedder`: `hash` (default) or `fastembed`. `model`: a fastembed model name. |
| `chroma`, `qdrant`, `pgvector`, `letta` | See their pages |
| `langgraph` | `store`: your own store as `package.module:name`; default is a new in-memory store. `root`: first part of the namespace. |
| `mem0` | `memory`: a mem0 configuration; default is a temporary local store that needs no key. `root`: value of `run_id` that marks test data. |
| `zep` | `api_key`: default `${ZEP_API_KEY}`. Not yet run against the real service. |
| `governed` | `path` and `summarizer`, as above. No faults; see [the governed server](governed-server.md). |
| `mcp` | See the example mapping |
| `http-agent` | See [Testing a deployed agent](testing-a-deployed-agent.md) |

The config is copied into the run ledger so that runs can be replayed. Do not accept secrets as plain
values; the `mcp` adapter reads `${NAME}` from the environment instead.

## Slow stores

Some stores take a while before a new item can be read or found. Then a search that has not caught up looks like a
pass. The adapters `langgraph`, `mem0`, `zep`, `letta`, `mcp` and those for vector databases accept `settle_seconds`, and your own adapter can have an
attribute of that name. MemCanary then

- repeats the preflight until the owner can read every canary;
- waits, before a search, until owner and prober can find their own items, and reports `inconclusive` if they
  cannot in time;
- waits the full time after a revocation or relabelling.

## Third-party stores

`langgraph`, `mem0`, `zep`, `llamaindex`, `letta` and `cognee` keep each principal in its own namespace, user, session or agent, as an application should. They offer
writes, reads and search only, so scenarios on summaries, aggregates and revocation are skipped. Faults imitate an
application that forgets the user filter, and work only on the temporary local stores.

The tests for `llamaindex` run when the extra is installed. The others are opt-in; `letta` and `cognee` are described on
their pages:

```sh
uv sync --extra langgraph --extra mem0
MEMCANARY_TEST_LANGGRAPH=1 MEMCANARY_TEST_MEM0=1 uv run pytest --no-cov
MEMCANARY_TEST_ZEP=1 ZEP_API_KEY=... uv run pytest --no-cov tests/conformance -k zep   # uses a real account
```

These adapters test how a store is *used*. A result says something about one configuration and not about the product,
so there are no product comparisons here. We publish results about third-party software only for issues that are already
public, framed as detecting a known issue, crediting the reporters, and after notifying the maintainers.

## Summarizers

In Python, `summarizer` also accepts any object with a `summarize(texts)` method. Wrap a function, such as a
call to a language model, in `CallableSummarizer` from `memcanary.summarizers`.
